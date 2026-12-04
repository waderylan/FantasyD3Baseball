"""Independent full-calendar replay and official school schedule comparisons."""
import copy
import datetime as dt
import json
import io
import re
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlsplit
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bs4 import BeautifulSoup
from django.test import SimpleTestCase, TestCase
from django.core.management import call_command
from django.core.management.base import CommandError

from .ingestion import store_schedule
from .models import Conference, HittingGameLog, Player, RealGame, RealTeam, ScheduledGame
from .sources import SourceError, parse_calendar_json, read_capture


ROOT = Path(__file__).parent / 'source_fixtures' / 'game_coverage2026'
START, END = dt.date(2026, 1, 1), dt.date(2026, 12, 31)


def captures():
    manifest = json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8'))
    feeds = []
    for feed in manifest['discovery']:
        raw, _ = read_capture(ROOT / manifest['captures'][feed['calendar_api_url']]['metadata'])
        feeds.append((feed, json.loads(raw)))
    return manifest, feeds


def parse(feed, events, **changes):
    return parse_calendar_json(json.dumps(events), conference_slug=feed['conference'], source_url=feed['calendar_url'],
                               sport=feed['sport'], start=START, end=END, **changes)


def clock(value):
    value = value.lower().replace('.', '').replace(' ', '')
    if value in {'noon', '12noon'}:
        return 12, 0
    match = re.match(r'^(\d{1,2})(?::(\d\d))?(am|pm)', value)
    return ((int(match[1]) % 12) + (12 if match[3] == 'pm' else 0), int(match[2] or '0')) if match else value


def school_comparison(manifest, feeds):
    """Match independent school grid rows by official host and numeric box ID.

    No date, score, or opponent-name guess establishes a correspondence. The
    publisher can crosswire those IDs; report those disagreements explicitly.
    """
    def host(url):
        return (urlsplit(url).hostname or '').lower().removeprefix('www.')

    index = defaultdict(list)
    for feed, events in feeds:
        for event in events:
            for side, identity, reverse in [('school', 'nexus_game_id', False), ('opponent', 'opp_nexus_game_id', True)]:
                key = host(event[side].get('athletics_website') or ''), feed['sport'], str(event.get(identity))
                if key[0] and event.get(identity):
                    index[key].append((feed, event, reverse))
    reports = []
    for url, capture in manifest['captures'].items():
        if '/schedule/' not in url:
            continue
        sport = 'softball' if '/softball/' in url else 'baseball'
        content, _ = read_capture(ROOT / capture['metadata'])
        soup = BeautifulSoup(content, 'html.parser')
        rows = soup.select('tr.sidearm-schedule-game')
        matches, disagreements = [], []
        for row in rows:
            cells = row.find_all('td', recursive=False)
            box = row.select_one('.sidearm-schedule-game-links-boxscore a[href]')
            number = re.search(r'/boxscore/(\d+)', box['href']) if box else None
            if number is None:
                continue
            for feed, event, reverse in index.get((host(url), sport, number[1]), []):
                date = dt.datetime.strptime(cells[0].get_text(' ', strip=True).split(' (')[0], '%B %d, %Y').date().isoformat()
                result = cells[-2].get_text(' ', strip=True)
                score = re.search(r'([WLT]),\s*(\d+)\s*[-\u2013]\s*(\d+)', result)
                published = event.get('result') or {}
                expected = [published.get('opponent_score' if reverse else 'team_score'), published.get('team_score' if reverse else 'opponent_score')]
                same_score = score is None or expected == [score[2], score[3]]
                match = {'event': f'{feed["conference"]}:{sport}:{event["id"]}', 'nexus_game_id': number[1],
                         'school_date': date, 'conference_date': event['date'][:10],
                         'school_time': cells[1].get_text(' ', strip=True), 'conference_time': event.get('time') or '',
                         'conference_timezone': event.get('timezone'), 'school_result': result,
                         'conference_school_score': expected, 'date_match': date == event['date'][:10],
                         'score_match': same_score}
                match['clock_match'] = clock(match['school_time']) == clock(match['conference_time'])
                matches.append(match)
                if not match['date_match'] or not same_score:
                    disagreements.append(match)
        if matches:
            reports.append({'url': url, 'capture': capture['metadata'], 'school_rows': len(rows), 'linked_rows': len(matches),
                            'date_disagreements': sum(not m['date_match'] for m in matches),
                            'score_disagreements': sum(not m['score_match'] for m in matches),
                            'clock_label_differences': sum(not m['clock_match'] for m in matches),
                            'disagreements': disagreements})
    return reports


def build_report():
    manifest, feeds = captures()
    report = {'schema': 1, 'season': 2026, 'window': [START.isoformat(), END.isoformat()],
              'source_manifest': 'game_coverage2026/manifest.json', 'feeds': [], 'raw_rows': 0, 'parsed_rows': 0,
              'status_counts': Counter(), 'quarantines': [], 'utc_day_crossings': [], 'neutral_false_rows': 0,
              'neutral_unknown_rows': 0, 'paired_id_rows': 0}
    cross_conference = defaultdict(list)
    for feed, events in feeds:
        errors = []
        games = parse(feed, events, errors=errors)
        report['raw_rows'] += len(events)
        report['parsed_rows'] += len(games)
        report['quarantines'].extend(errors)
        report['status_counts'].update(game['status'] for game in games)
        report['feeds'].append({'conference': feed['conference'], 'sport': feed['sport'], 'source_url': feed['calendar_api_url'],
            'raw_rows': len(events), 'parsed_rows': len(games), 'errors': len(errors), 'statuses': dict(Counter(g['status'] for g in games))})
        for event in events:
            report['paired_id_rows'] += bool(event.get('opp_game_id'))
            report['neutral_false_rows'] += event['location_indicator'] == 'N' and event.get('neutral_hometeam') is False
            report['neutral_unknown_rows'] += event['location_indicator'] == 'N' and event.get('neutral_hometeam') is None
            if event.get('date_utc') and event['date'][:10] != event['date_utc'][:10]:
                report['utc_day_crossings'].append(f'{feed["conference"]}:{feed["sport"]}:{event["id"]}')
            result = event.get('result') or {}
            hosts = [(urlsplit(event[side].get('athletics_website') or '').hostname or '').lower().removeprefix('www.')
                     for side in ('school', 'opponent')]
            if all(hosts) and event.get('date_utc') and not event.get('tba') and not event.get('all_day') and result.get('status') in {'W', 'L', 'T'}:
                identity = (feed['sport'], event['date_utc'], tuple(sorted(zip(hosts, [result.get('team_score'), result.get('opponent_score')]))))
                cross_conference[identity].append(f'{feed["conference"]}:{feed["sport"]}:{event["id"]}')
    duplicates = [events for events in cross_conference.values() if len({key.split(':')[0] for key in events}) > 1]
    report['cross_conference'] = {'exact_shared_fixture_groups': len(duplicates),
        'source_rows': sum(map(len, duplicates)), 'identity': 'sport, exact UTC start, official school hosts, and host-associated scores',
        'examples': duplicates[:6]}
    report['school_comparisons'] = school_comparison(manifest, feeds)
    report['limitations'] = [
        'School checks cover five member-school schedules linked by exact official host and box ID; they do not establish all-school season coverage.',
        'Four linked CCIW rows disagree with their school box identities; one also has a different local date. No source identity or result was guessed or rewritten.',
        'Clock label differences include unspecified school time zones and later start-time edits; they are not proven timestamp errors.',
        'Neutral rows without an explicit home designation retain publisher ordering; physical home status remains unconfirmed.',
        'Nine malformed final events remain quarantined: seven missing opponents and two missing scores. Their feeds cannot authorize omission-based removals.',
        '366 fixtures appear in two selected conference feeds. Source snapshots preserve both records; concatenating those feeds in the college schedule UI displays both.',
    ]
    return report


class IndependentCalendarTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manifest, cls.feeds = captures()

    def event(self, conference, sport, number):
        feed, events = next((f, e) for f, e in self.feeds if f['conference'] == conference and f['sport'] == sport)
        return feed, copy.deepcopy(next(e for e in events if e['id'] == number))

    def test_complete_twenty_feed_status_and_quarantine_counts(self):
        report = build_report()
        self.assertEqual(len(report['feeds']), 20)
        self.assertEqual((report['raw_rows'], report['parsed_rows']), (6098, 6084))
        self.assertEqual(report['status_counts'], {'FINAL': 5671, 'CANCELLED': 242, 'POSTPONED': 131, 'UPCOMING': 35, 'SUSPENDED': 4, 'IN_PROGRESS': 1})
        self.assertEqual({e['source_id'] for e in report['quarantines']}, {88185, 88186, 61615, 75111, 161303, 161304, 161323, 164339, 164344})
        self.assertEqual((report['neutral_false_rows'], report['neutral_unknown_rows'], report['paired_id_rows']), (337, 962, 1969))
        self.assertEqual((report['cross_conference']['exact_shared_fixture_groups'], report['cross_conference']['source_rows']), (366, 732))

    def test_school_schedule_oracle_preserves_actual_publisher_disagreements(self):
        pages = school_comparison(self.manifest, self.feeds)
        self.assertEqual((len(pages), sum(p['linked_rows'] for p in pages)), (5, 200))
        self.assertEqual(sum(p['date_disagreements'] for p in pages), 1)
        self.assertEqual(sum(p['score_disagreements'] for p in pages), 4)
        self.assertEqual({d['event'] for p in pages for d in p['disagreements']},
                         {'cciw:baseball:89621', 'cciw:baseball:89618', 'cciw:softball:88010', 'cciw:softball:87999'})

    def test_thirty_eight_utc_next_day_events_keep_publisher_local_date(self):
        checked = 0
        for feed, events in self.feeds:
            for event in events:
                if not event.get('date_utc') or event['date'][:10] == event['date_utc'][:10]:
                    continue
                game = parse(feed, [event])[0]
                self.assertEqual(game['date'].isoformat(), event['date'][:10])
                self.assertEqual(game['source_timezone'], event.get('timezone') or '')
                self.assertEqual(game['source_details']['utc_datetime'], event['date_utc'])
                checked += 1
        self.assertEqual(checked, 38)

    def test_actual_neutral_away_designation_and_nonfinal_source_statuses(self):
        feed, event = self.event('centennial', 'baseball', 92732)
        self.assertIs(event['neutral_hometeam'], False)
        self.assertEqual(parse(feed, [event])[0]['away_team_name'], event['school']['title'].strip())
        for conference, sport, number, expected in [('centennial', 'baseball', 92690, 'CANCELLED'),
                ('centennial', 'baseball', 92706, 'POSTPONED'), ('centennial', 'baseball', 92543, 'SUSPENDED'),
                ('empire8', 'baseball', 78460, 'IN_PROGRESS')]:
            feed, event = self.event(conference, sport, number)
            with self.subTest(event=number):
                self.assertEqual(parse(feed, [event])[0]['status'], expected)

    def test_captured_doubleheader_changes_home_side_without_restarting_game_number(self):
        feed, first = self.event('centennial', 'baseball', 92735)
        _, second = self.event('centennial', 'baseball', 92736)
        games = sorted(parse(feed, [first, second]), key=lambda game: game['game_number'])
        self.assertEqual([game['game_number'] for game in games], [1, 2])
        self.assertEqual(games[0]['home_team_name'], first['school']['title'].strip())
        self.assertEqual(games[1]['away_team_name'], second['school']['title'].strip())

    def test_checked_in_report_matches_the_captured_evidence(self):
        expected = json.loads((ROOT.parent / 'schedule_review2026.reviewed.json').read_text(encoding='utf-8'))
        self.assertEqual(build_report(), expected)

    def test_conflicting_paired_status_or_known_time_quarantines_both_records(self):
        feed, event = self.event('cciw', 'baseball', 88586)
        for field, value in [('status', 'C'), ('time', '11:59 P.M.'), ('date_utc', '2026-02-13T23:59:00')]:
            first, second = copy.deepcopy(event), copy.deepcopy(event)
            second['id'] = 999999
            first['opp_game_id'], second['opp_game_id'] = second['id'], first['id']
            second[field] = value
            errors = []
            with self.subTest(field=field):
                self.assertEqual(parse(feed, [first, second], errors=errors), [])
                self.assertEqual(len(errors), 1)

    def test_publisher_local_year_end_can_have_next_year_utc_start(self):
        feed, event = self.event('cciw', 'baseball', 88586)
        event.update(date='2026-12-31T23:00:00', date_utc='2027-01-01T05:00:00', timezone='CT')
        game = parse(feed, [event])[0]
        self.assertEqual(game['date'], dt.date(2026, 12, 31))
        self.assertEqual(game['start_time_utc'].year, 2027)

    def test_selected_sport_and_year_do_not_accept_another_universe(self):
        feed, event = self.event('cciw', 'baseball', 88586)
        wrong_year = copy.deepcopy(event)
        wrong_year['date'] = '2025' + event['date'][4:]
        self.assertEqual(parse(feed, [wrong_year]), [])
        event['sport']['global_sport_shortname'] = 'softball'
        with self.assertRaises(SourceError):
            parse(feed, [event])


class OfflineScheduleAuditCommandTests(SimpleTestCase):
    def test_full_scope_matches_independent_oracle_without_database_or_network(self):
        from .schedule_audit import audit_schedules
        with patch('socket.getaddrinfo', side_effect=AssertionError('Audit attempted DNS')):
            report = audit_schedules(manifest_path=ROOT / 'manifest.json', season=2026, sport='all', capture_dirs=[])
        independent = build_report()
        for field in ('raw_rows', 'parsed_rows', 'status_counts', 'utc_day_crossings', 'neutral_false_rows', 'neutral_unknown_rows', 'paired_id_rows'):
            self.assertEqual(report[field], independent[field], field)
        self.assertEqual(report['school_coverage']['linked_rows'], 200)
        self.assertEqual(report['school_coverage']['compared_school_sports'], 5)
        self.assertGreater(len(report['school_coverage']['missing_captures']), 100)
        self.assertEqual(report['cross_conference']['exact_shared_fixture_groups'], 366)
        self.assertEqual(report['failures'], 13)

    def test_command_filters_sources_and_writes_json_even_on_source_failure(self):
        output = io.StringIO()
        call_command('audit_schedules', season=2026, sport='baseball', conference=['nescac'], capture_dir=[], stdout=output)
        report = json.loads(output.getvalue())
        self.assertEqual((len(report['feeds']), report['raw_rows'], report['parsed_rows']), (1, 288, 288))
        self.assertEqual(report['failures'], 0)
        with TemporaryDirectory() as directory:
            output = io.StringIO()
            filename = Path(directory) / 'audit.json'
            with self.assertRaises(CommandError):
                call_command('audit_schedules', season=2026, sport='softball', conference=['cciw'], capture_dir=[], report=str(filename), stdout=output)
            report = json.loads(output.getvalue())
            self.assertEqual(report['failures'], 4)
            self.assertEqual(json.loads(filename.read_text(encoding='utf-8')), report)

    def test_wrong_season_or_uncaptured_conference_is_rejected(self):
        for changes in ({'season': 2025}, {'conference': ['uncaptured']}):
            with self.subTest(changes=changes), self.assertRaises(CommandError):
                call_command('audit_schedules', stdout=io.StringIO(), **{'season': 2026, 'sport': 'all', **changes})


class IndependentScheduleSnapshotTests(TestCase):
    def setUp(self):
        self.conference = Conference.objects.create(name='CCIW', slug='cciw')
        self.other = Conference.objects.create(name='Other', slug='other')
        _, feeds = captures()
        self.feed, events = next((f, e) for f, e in feeds if f['conference'] == 'cciw' and f['sport'] == 'baseball')
        self.game = parse(self.feed, [next(e for e in events if e['id'] == 88586)])[0]
        self.day = self.game['date']

    def existing(self, identity, **changes):
        return ScheduledGame.objects.create(conference=changes.pop('conference', self.conference), sport=changes.pop('sport', 'baseball'),
            date=changes.pop('date', self.day), source_event_id=identity, home_team_name='Home', away_team_name='Away', **changes)

    def store(self, games, **changes):
        return store_schedule(self.conference, games, sport='baseball', start=self.day, end=self.day,
                              complete=True, **changes)

    def test_omission_retirement_stays_within_conference_sport_year_and_window(self):
        stale = self.existing('cciw:baseball:999')
        protected = [self.existing('other:baseball:999', conference=self.other),
                     self.existing('cciw:softball:999', sport='softball'),
                     self.existing('cciw:baseball:998', date=self.day.replace(year=2025)),
                     self.existing('cciw:baseball:997', date=self.day + dt.timedelta(days=1))]
        home = RealTeam.objects.create(name='Home', abbreviation='HOME')
        away = RealTeam.objects.create(name='Away', abbreviation='AWAY')
        real = RealGame.objects.create(date=self.day, home_team=home, away_team=away)
        player = Player.objects.create(first_name='Retained', last_name='Player', real_team=home, season=2026, position='IF')
        log = HittingGameLog.objects.create(game=real, player=player)
        self.store([self.game])
        stale.refresh_from_db()
        self.assertEqual(stale.status, 'REMOVED')
        for row in protected:
            row.refresh_from_db()
            self.assertEqual(row.status, 'UPCOMING')
        self.assertTrue(HittingGameLog.objects.filter(pk=log.pk, game=real).exists())

    def test_quarantine_or_unconfirmed_empty_response_never_retires_old_rows(self):
        stale = self.existing('cciw:baseball:999')
        self.store([self.game], source_errors=[{'source_id': 88185, 'error': 'Missing final scores'}])
        stale.refresh_from_db()
        self.assertEqual(stale.status, 'UPCOMING')
        self.store([])
        stale.refresh_from_db()
        self.assertEqual(stale.status, 'UPCOMING')

    def test_reschedule_and_reappearing_event_update_existing_source_identity(self):
        self.store([self.game])
        row = ScheduledGame.objects.get(source_event_id=self.game['source_event_id'])
        ScheduledGame.objects.filter(pk=row.pk).update(status='REMOVED')
        moved = {**self.game, 'date': self.day + dt.timedelta(days=1), 'status': 'POSTPONED'}
        store_schedule(self.conference, [moved], sport='baseball', start=self.day,
                       end=self.day + dt.timedelta(days=1), complete=True)
        row.refresh_from_db()
        self.assertEqual((row.date, row.status), (moved['date'], 'POSTPONED'))
        self.assertEqual(ScheduledGame.objects.count(), 1)
