"""Official 2026 SCIAC source evidence, replayed without network access."""
import datetime as dt
import io
import json
import tempfile
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase

from competition.models import League
from competition.services import eligible_coaches, eligible_players
from league.catalog_discovery import parse_standings
from league.catalog_sciac import SCIAC_TEAM_ALIASES, SCIAC_VERIFIED_SEASON
from league.catalog_sources import conference_defaults, conference_teams
from league.ingestion import discover_games, validate_game_totals
from league.models import Conference, ConferenceMembership, Player, RealTeam, ScheduledGame
from league.published_totals import compare_published_totals
from league.sources import (SourceError, calendar_api_url, canonical_url, normalize_name,
                           parse_boxscore, parse_calendar_json, parse_season_totals, read_capture)


ROOT = Path(__file__).parent / 'source_fixtures' / 'sciac2026'
MANIFEST = json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8'))
START, END = dt.date(2026, 1, 1), dt.date(2026, 12, 31)


def content(filename):
    return read_capture(ROOT / filename)[0]


def captured_fetch(url, **kwargs):
    key = canonical_url(url)
    if key not in MANIFEST['captures']:
        raise AssertionError(f'Uncaptured source request: {url}')
    return content(MANIFEST['captures'][key]['metadata'])


def feed_games(feed):
    errors = []
    games = parse_calendar_json(content(feed['api_capture']), conference_slug='sciac',
                                source_url=feed['calendar_url'], sport=feed['sport'],
                                start=START, end=END, errors=errors)
    return games, errors


class SciacCapturedSourcesTests(SimpleTestCase):
    def test_memberships_are_verified_separately_for_both_2026_sports(self):
        self.assertEqual(SCIAC_VERIFIED_SEASON, 2026)
        self.assertEqual(len(conference_teams('sciac', 'baseball')), 9)
        self.assertEqual(len(conference_teams('sciac', 'softball')), 8)
        self.assertNotIn('SCICALTECH', {team[1] for team in conference_teams('sciac', 'softball')})
        for feed in MANIFEST['feeds']:
            with self.subTest(sport=feed['sport']):
                members = parse_standings(content(feed['standings_capture']),
                    source_url=feed['standings_url'], season=2026, sport=feed['sport'])
                self.assertEqual([row['label'] for row in members], feed['members'])
                labels = {normalize_name(row['label']) for row in members}
                for name, abbreviation, host in conference_teams('sciac', feed['sport']):
                    variants = {normalize_name(value) for value in [name, *SCIAC_TEAM_ALIASES[abbreviation]]}
                    self.assertEqual(len(labels & variants), 1, name)
                self.assertFalse(any('azusa' in name.lower() for name in labels))
                with self.assertRaises(SourceError):
                    parse_standings(content(feed['standings_capture']), source_url=feed['standings_url'],
                                    season=2027, sport=feed['sport'])

    def test_complete_calendars_keep_every_valid_event_and_report_seven_identical_opponents(self):
        expected = {
            'baseball': (286, 281, {'FINAL': 269, 'UPCOMING': 11, 'CANCELLED': 1}, 262, 71, 16),
            'softball': (259, 257, {'FINAL': 241, 'UPCOMING': 12, 'CANCELLED': 4}, 240, 92, 34),
        }
        for feed in MANIFEST['feeds']:
            with self.subTest(sport=feed['sport']):
                games, errors = feed_games(feed)
                actual = (len(json.loads(content(feed['api_capture']))), len(games), dict(Counter(g['status'] for g in games)),
                          sum(g['status'] == 'FINAL' and bool(g['box_score_url']) for g in games),
                          sum(g['game_number'] > 1 for g in games),
                          sum(g['source_details']['location_indicator'] == 'N' for g in games))
                self.assertEqual(actual, expected[feed['sport']])
                self.assertEqual(errors, feed['source_errors'])
                self.assertTrue(all('identical opponents' in error['error'] for error in errors))
                self.assertEqual(len({g['source_event_id'] for g in games}), len(games))
                self.assertTrue(all(g['source_event_id'].startswith(f'sciac:{feed["sport"]}:') for g in games))
                self.assertTrue(all(START <= g['date'] <= END for g in games))
                self.assertTrue(all(g['home_score'] is None and g['away_score'] is None
                                    for g in games if g['status'] == 'UPCOMING'))

    def test_local_dates_neutral_orientation_and_doubleheaders_are_preserved(self):
        games = {g['source_event_id']: g for feed in MANIFEST['feeds'] for g in feed_games(feed)[0]}
        baseball = games['sciac:baseball:60377']
        self.assertEqual(baseball['date'], dt.date(2026, 2, 24))
        self.assertEqual(baseball['start_time_utc'], dt.datetime(2026, 2, 25, 2, tzinfo=dt.timezone.utc))
        self.assertEqual(baseball['source_details']['location_indicator'], 'N')
        self.assertEqual((baseball['away_team_name'], baseball['home_team_name']),
                         ('Whittier College', 'Westcliff University'))
        softball = games['sciac:softball:60453']
        self.assertEqual(softball['date'], dt.date(2026, 2, 5))
        self.assertEqual(softball['start_time_utc'], dt.datetime(2026, 2, 6, 1, tzinfo=dt.timezone.utc))
        self.assertEqual(softball['game_number'], 2)
        self.assertEqual(games['sciac:baseball:60024']['game_number'], 2)
        for game in games.values():
            self.assertEqual(game['date'].isoformat(), game['source_details']['local_datetime'][:10])

    def test_existing_sidearm_adapter_discovers_both_full_feeds(self):
        conference = Conference(slug='sciac', **conference_defaults('sciac'))
        self.assertEqual(conference.adapter, 'sidearm')
        for feed in MANIFEST['feeds']:
            api = calendar_api_url(content(feed['calendar_capture']), calendar_url=feed['calendar_url'], start=START, end=END)
            self.assertEqual(canonical_url(api), canonical_url(feed['api_url']))
            errors = []
            with patch('league.ingestion.fetch_source', side_effect=captured_fetch):
                games = discover_games(conference, sport=feed['sport'], start=START, end=END, source_errors=errors)
            self.assertEqual(len(games), feed['parsed_events'])
            self.assertEqual(errors, feed['source_errors'])

    def test_both_cumulative_sources_cover_exactly_the_verified_programs(self):
        for feed in MANIFEST['feeds']:
            totals = parse_season_totals(content(feed['stats_capture']), season=2026, sport=feed['sport'])
            self.assertEqual(totals, feed['season_totals'])
            self.assertEqual(set(totals['hitting']), set(feed['members']))
            self.assertEqual(set(totals['pitching']), set(feed['members']))
            with self.assertRaises(SourceError):
                parse_season_totals(content(feed['stats_capture']), season=2027, sport=feed['sport'])
        baseball = MANIFEST['feeds'][0]['season_totals']
        softball = MANIFEST['feeds'][1]['season_totals']
        self.assertEqual(baseball['hitting']['Claremont-Mudd-Scripps']['hr'], 107)
        self.assertEqual(baseball['pitching']['Chapman']['outs'], 1082)
        self.assertEqual(softball['hitting']['Redlands']['hits'], 517)
        self.assertEqual(softball['pitching']['Redlands']['outs'], 957)

    def test_twenty_four_actual_boxes_match_calendar_scores_and_independent_published_totals(self):
        passed = []
        for case in MANIFEST['boxscores']:
            if case['status'] != 'passed':
                continue
            with self.subTest(event=case['game']['source_event_id']):
                raw = content(case['capture'])
                game = {**case['game'], 'date': dt.date.fromisoformat(case['game']['date'])}
                parsed = parse_boxscore(raw, teams=case['teams'], game_date=game['date'], sport=case['sport'])
                validate_game_totals(parsed, game)
                self.assertEqual(compare_published_totals(raw, parsed), case['published'])
                self.assertEqual(sum(map(len, parsed['hitting'].values())), case['hitting'])
                self.assertEqual(sum(map(len, parsed['pitching'].values())), case['pitching'])
                passed.append(case)
        self.assertEqual(Counter(row['sport'] for row in passed), {'baseball': 12, 'softball': 12})

    def test_unidentified_pitcher_before_a_home_run_remains_an_explicit_source_failure(self):
        cases = [case for case in MANIFEST['boxscores'] if case['status'] == 'error']
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0]['game']['source_event_id'], 'sciac:baseball:60184')
        case = cases[0]
        with self.assertRaisesRegex(SourceError, 'home run follows an unidentified pitching change'):
            parse_boxscore(content(case['capture']), teams=case['teams'],
                           game_date=dt.date.fromisoformat(case['game']['date']), sport=case['sport'])

    def test_external_school_caption_aliases_require_the_verified_official_host(self):
        case = next(row for row in MANIFEST['boxscores'] if row['game']['source_event_id'] == 'sciac:baseball:60022')
        feed = next(row for row in MANIFEST['feeds'] if row['sport'] == 'baseball')
        raw_event = next(row for row in json.loads(content(feed['api_capture'])) if str(row['id']) == '60022')
        for side in ('school', 'opponent'):
            if 'bethesda' in raw_event[side].get('athletics_website', ''):
                raw_event[side]['athletics_website'] = 'https://unrelated.example.edu/'
        game = parse_calendar_json(json.dumps([raw_event]), conference_slug='sciac', source_url=feed['calendar_url'],
                                   sport='baseball', start=START, end=END)[0]
        aliases = {game[side + '_team_name']: game[side + '_source']['aliases'] for side in ('away', 'home')}
        with self.assertRaisesRegex(SourceError, 'Cannot identify stat table team'):
            parse_boxscore(content(case['capture']), teams=aliases, game_date=game['date'], sport='baseball')


class SciacCatalogCommandTests(TestCase):
    def test_catalog_setup_enables_both_private_league_pools_with_annual_memberships(self):
        call_command('setup_catalog', season=2026, sport='all', conference=['sciac'], stdout=io.StringIO())
        conference = Conference.objects.get(slug='sciac')
        user = get_user_model().objects.create_user('sciac-commissioner')
        for sport, count in [('baseball', 9), ('softball', 8)]:
            memberships = ConferenceMembership.objects.filter(conference=conference, season=2026, sport=sport)
            self.assertEqual(memberships.count(), count)
            league = League.objects.create(name=f'SCIAC {sport}', commissioner=user, sport=sport, season=2026)
            league.conferences.add(conference)
            for membership in memberships:
                self.assertEqual(membership.source_url, f'https://thesciac.org/standings.aspx?path={sport}')
                Player.objects.create(real_team=membership.team, season=2026, first_name='Fixture',
                                      last_name='Player', position='IF')
            self.assertEqual(eligible_players(league).count(), count)
            self.assertEqual(eligible_coaches(league).count(), count)
        self.assertEqual(RealTeam.objects.count(), 17)
        call_command('setup_catalog', season=2026, sport='all', conference=['sciac'], stdout=io.StringIO())
        self.assertEqual(ConferenceMembership.objects.count(), 17)

    def test_separate_schedule_command_reports_both_full_feeds_without_hiding_quarantines(self):
        call_command('setup_catalog', season=2026, sport='all', conference=['sciac'], stdout=io.StringIO())
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / 'schedule.json'
            with patch('league.ingestion.fetch_source', side_effect=captured_fetch):
                with self.assertRaises(CommandError):
                    call_command('scrape_schedule', season=2026, sport='all', conference=['sciac'],
                                 dry_run=True, report=str(report), stdout=io.StringIO())
            result = json.loads(report.read_text())
        self.assertEqual(result['failures'], 7)
        self.assertEqual([(row['sport'], row['games']) for row in result['sources']],
                         [('baseball', 281), ('softball', 257)])
        self.assertEqual(ScheduledGame.objects.count(), 0)
