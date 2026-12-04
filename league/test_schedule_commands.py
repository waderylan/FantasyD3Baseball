"""Schedule scraper routing, source lifecycle transport, and zero-score safety."""
import copy
import datetime as dt
import io
import json
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from django.core.management import call_command
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from league.api_views import ingest_schedule
from league.models import Conference, ScheduledGame
from league.sources import parse_calendar_json, read_capture


ROOT = Path(__file__).parent / 'source_fixtures' / 'game_coverage2026'


class ScheduleStatusTests(SimpleTestCase):
    def test_display_identity_uses_exact_hosts_utc_and_scores_without_merging_doubleheaders(self):
        event = {'id': 1, 'date': '2026-03-01T12:00:00', 'date_utc': '2026-03-01T17:00:00',
                 'time': '12:00 PM', 'location_indicator': 'H', 'status': 'O',
                 'school': {'title': 'Home', 'athletics_website': 'https://www.home.example'},
                 'opponent': {'title': 'Away', 'athletics_website': 'https://away.example'},
                 'result': {'team_score': '3', 'opponent_score': '2', 'status': 'W'}}
        options = {'source_url': 'https://example.org', 'start': dt.date(2026, 1, 1), 'end': dt.date(2026, 12, 31)}
        first = parse_calendar_json(json.dumps([event]), conference_slug='one', **options)[0]
        counterpart = {**event, 'id': 5, 'school': event['opponent'], 'opponent': event['school'],
                       'location_indicator': 'A', 'result': {'team_score': '2', 'opponent_score': '3', 'status': 'L'}}
        other = parse_calendar_json(json.dumps([counterpart]), conference_slug='two', **options)[0]
        self.assertEqual(first['source_details']['display_fixture_key'], other['source_details']['display_fixture_key'])
        counterpart['date_utc'] = '2026-03-01T20:00:00'
        second_game = parse_calendar_json(json.dumps([counterpart]), conference_slug='two', **options)[0]
        self.assertNotEqual(first['source_details']['display_fixture_key'], second_game['source_details']['display_fixture_key'])
        counterpart['tba'] = True
        unknown = parse_calendar_json(json.dumps([counterpart]), conference_slug='two', **options)[0]
        self.assertNotIn('display_fixture_key', unknown['source_details'])
        second = copy.deepcopy(event)
        second['id'] = 2
        doubleheader = parse_calendar_json(json.dumps([event, second]), conference_slug='one', **options)
        self.assertEqual([game['game_number'] for game in doubleheader], [1, 2])
        self.assertNotEqual(doubleheader[0]['source_details']['display_fixture_key'], doubleheader[1]['source_details']['display_fixture_key'])
        second['school']['title'] = 'Other home display'
        second['opponent']['title'] = 'Other away display'
        ambiguous = parse_calendar_json(json.dumps([event, second]), conference_slug='one', **options)
        self.assertTrue(all('display_fixture_key' not in game['source_details'] for game in ambiguous))

    def test_initialized_zero_scores_do_not_make_a_future_game_final(self):
        event = {'id': 1, 'date': '2027-03-01T12:00:00', 'location_indicator': 'H', 'status': 'O',
                 'school': {'title': 'Home'}, 'opponent': {'title': 'Away'},
                 'result': {'team_score': '0', 'opponent_score': '0', 'status': None}}
        options = {'conference_slug': 'test', 'source_url': 'https://example.org',
                   'start': dt.date(2027, 1, 1), 'end': dt.date(2027, 12, 31)}
        self.assertEqual(parse_calendar_json(json.dumps([event]), **options)[0]['status'], 'UPCOMING')
        event['result']['status'] = 'I'
        self.assertEqual(parse_calendar_json(json.dumps([event]), **options)[0]['status'], 'IN_PROGRESS')
        event['result']['status'] = 'T'
        self.assertEqual(parse_calendar_json(json.dumps([event]), **options)[0]['status'], 'FINAL')


class ScheduleCommandRoutingTests(TestCase):
    def test_actual_scraper_routes_two_conferences_both_sports_and_refreshes_full_window(self):
        manifest = json.loads((ROOT / 'manifest.json').read_text())
        feeds = [feed for feed in manifest['discovery'] if feed['conference'] in {'centennial', 'liberty'}]
        for slug in ('centennial', 'liberty'):
            source = {feed['sport']: feed['calendar_url'] for feed in feeds if feed['conference'] == slug}
            Conference.objects.create(name=slug, slug=slug, calendar_url=source['baseball'], softball_calendar_url=source['softball'])
        calls = []

        def captured_fetch(url, **options):
            calls.append((url, options))
            parsed = urlsplit(url)
            if 'responsive-calendar' in parsed.path:
                query = parse_qs(parsed.query)
                self.assertEqual(query['start'], ['2026-02-20'])
                self.assertEqual(query['end'], ['2026-02-22 23:59:59'])
                matched = next(feed['calendar_api_url'] for feed in feeds
                               if urlsplit(feed['calendar_api_url']).hostname == parsed.hostname
                               and parse_qs(urlsplit(feed['calendar_api_url']).query)['sport_id'] == query['sport_id'])
            else:
                matched = url
            return read_capture(ROOT / manifest['captures'][matched]['metadata'])[0]

        with tempfile.TemporaryDirectory() as directory, patch('league.ingestion.fetch_source', side_effect=captured_fetch):
            report = Path(directory) / 'schedule.json'
            call_command('scrape_schedule', conference=['all'], season=2026, sport='all', start_date='2026-02-20',
                         end_date='2026-02-22', refresh=True, report=str(report), stdout=io.StringIO())
            result = json.loads(report.read_text())
        self.assertEqual(len(calls), 8)
        self.assertTrue(all(options['refresh'] for url, options in calls))
        self.assertEqual({(row['conference'], row['sport']) for row in result['sources']},
                         {(conference, sport) for conference in ('centennial', 'liberty') for sport in ('baseball', 'softball')})
        self.assertGreater(ScheduledGame.objects.count(), 0)
        for game in ScheduledGame.objects.select_related('conference'):
            self.assertTrue(game.source_event_id.startswith(f'{game.conference.slug}:{game.sport}:'))
            self.assertTrue(dt.date(2026, 2, 20) <= game.date <= dt.date(2026, 2, 22))
            self.assertTrue(game.source_url)


@override_settings(INGEST_SECRET='schedule-tests-secret')
class ScheduleTransportTests(TestCase):
    def setUp(self):
        self.conference = Conference.objects.create(name='Test', slug='test')

    def post(self, payload):
        request = RequestFactory().post('/api/ingest/schedule/', data=json.dumps(payload), content_type='application/json',
                                        HTTP_AUTHORIZATION='Bearer schedule-tests-secret')
        return ingest_schedule(request)

    def test_removed_progress_and_suspended_roundtrip_all_source_metadata(self):
        for index, status in enumerate(('REMOVED', 'IN_PROGRESS', 'SUSPENDED')):
            ScheduledGame.objects.create(conference=self.conference, source_event_id=f'test:baseball:{index}',
                date=dt.date(2026, 3, 1), away_team_name='Away', home_team_name='Home', status=status,
                source_url='https://example.org/calendar?path=baseball', source_timezone='ET',
                start_time_utc=dt.datetime(2026, 3, 2, 1, tzinfo=dt.timezone.utc),
                source_details={'utc_datetime': '2026-03-02T01:00:00', 'event_status': 'O'})
        output = io.StringIO()
        call_command('export_schedule', sport='baseball', conference='test', season=2026, stdout=output)
        payload = json.loads(output.getvalue())
        ScheduledGame.objects.all().delete()
        response = self.post(payload)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(set(ScheduledGame.objects.values_list('status', flat=True)), {'REMOVED', 'IN_PROGRESS', 'SUSPENDED'})
        for game in ScheduledGame.objects.all():
            self.assertEqual(game.source_timezone, 'ET')
            self.assertEqual(game.start_time_utc, dt.datetime(2026, 3, 2, 1, tzinfo=dt.timezone.utc))
            self.assertEqual(game.source_details['utc_datetime'], '2026-03-02T01:00:00')
        original = copy.deepcopy(payload['schedule'][0])
        fresh = {**original, 'source_event_id': 'test:baseball:new'}
        wrong_season = {**original, 'date': '2027-03-01'}
        response = self.post({'schedule': [fresh, wrong_season]})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(ScheduledGame.objects.filter(source_event_id='test:baseball:new').exists())
        self.assertEqual(ScheduledGame.objects.count(), 3)
        self.assertEqual(self.post({'schedule': []}).status_code, 200)
        self.assertEqual(ScheduledGame.objects.count(), 3)
