"""Replay official evidence behind stale legacy statistics and school conflicts."""
import datetime as dt
import json
from pathlib import Path
from unittest.mock import patch

from bs4 import BeautifulSoup
from django.test import SimpleTestCase, TestCase

from league.ingestion import TeamIdentityConflict, prepare_game_logs, resolve_team
from league.management.commands.scrape_stats import read_game
from league.models import RealTeam
from league.sources import SourceError, parse_boxscore, parse_calendar_json, read_capture


ROOT = Path(__file__).parent / 'source_fixtures' / 'legacy_statistics2026'
MANIFEST = json.loads((ROOT / 'manifest.json').read_text())


class LegacyStatisticsEvidenceTests(SimpleTestCase):
    def test_actual_purchase_doubleheader_ignores_trailing_school_whitespace(self):
        raw, metadata = read_capture(ROOT / MANIFEST['calendar_capture'])
        games = parse_calendar_json(raw, conference_slug='liberty', source_url='https://libertyleagueathletics.com',
                                    start=dt.date(2026, 1, 1), end=dt.date(2026, 12, 31))
        by_id = {game['source_event_id']: game for game in games}
        self.assertEqual(by_id['liberty:baseball:68133']['game_number'], 1)
        self.assertEqual(by_id['liberty:baseball:68134']['game_number'], 2)
        first = by_id['liberty:baseball:68133']
        second = by_id['liberty:baseball:68134']
        self.assertEqual(first['away_team_name'], second['away_team_name'])
        rockford = by_id['liberty:baseball:68122']
        self.assertEqual(rockford['duplicate_source_event_ids'], ['liberty:baseball:68985'])
        self.assertNotIn('liberty:baseball:68985', by_id)
        self.assertEqual(by_id['liberty:baseball:69061']['game_number'], 1)
        self.assertEqual(by_id['liberty:baseball:69062']['game_number'], 2)
        self.assertEqual(by_id['liberty:baseball:69061']['away_team_name'], by_id['liberty:baseball:69062']['home_team_name'])

    def test_doubleheader_reused_source_url_with_different_time_is_not_merged(self):
        event = {'id': 1, 'date': '2026-03-01T12:00:00', 'time': '12:00 PM', 'location_indicator': 'H',
                 'school': {'title': 'School'}, 'opponent': {'title': 'Opponent'},
                 'result': {'team_score': '3', 'opponent_score': '2', 'boxscore': {'url': '/same-box'}}}
        second = {**event, 'id': 2, 'time': '3:00 PM'}
        games = parse_calendar_json(json.dumps([event, second]), conference_slug='test', source_url='https://example.org',
                                    start=dt.date(2026, 1, 1), end=dt.date(2026, 12, 31))
        self.assertEqual([game['game_number'] for game in games], [1, 2])

    def test_six_official_games_replay_all_nine_corrected_batting_lines(self):
        count = 0
        for case in MANIFEST['cases']:
            with self.subTest(event=case['event']):
                raw, metadata = read_capture(ROOT / case['capture'])
                parsed = parse_boxscore(raw, teams=case['teams'], game_date=dt.date.fromisoformat(case['game']['date']), sport='baseball')
                for expected in case['expected']:
                    rows = [row for row in parsed['hitting'][expected['team']]
                            if (row['first_name'], row['last_name']) == (expected['first_name'], expected['last_name'])]
                    self.assertEqual(rows, [{key: value for key, value in expected.items() if key != 'team'}])
                    count += 1
        self.assertEqual(count, 9)

    def test_corrupted_extra_base_note_cannot_create_impossible_batting_line(self):
        case = next(case for case in MANIFEST['cases'] if case['event'].endswith(':68186'))
        raw, metadata = read_capture(ROOT / case['capture'])
        soup = BeautifulSoup(raw, 'html.parser')
        table = next(table for table in soup.select('table')
                     if table.select_one('thead') and 'AB' in table.thead.get_text(' ', strip=True)
                     and 'Jack Johnson' in table.get_text(' ', strip=True))
        notes = table.find_next_sibling('dl')
        self.assertIsNotNone(notes)
        label = soup.new_tag('dt')
        label.string = '3B:'
        value = soup.new_tag('dd')
        value.string = 'Jack Johnson'
        notes.extend([label, value])
        with self.assertRaisesMessage(SourceError, 'Impossible hitting totals for Jack Johnson'):
            parse_boxscore(str(soup), teams=case['teams'], game_date=dt.date.fromisoformat(case['game']['date']), sport='baseball')


class OfficialSchoolConflictTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.wheaton = RealTeam.objects.create(name='Wheaton College (Mass.)', abbreviation='WHEATONMA',
                                             aliases=['Wheaton (Mass.)'], roster_url='https://wheatoncollegelyons.com/sports/baseball/roster/2026')
        cls.wesleyan = RealTeam.objects.create(name='Wesleyan University', abbreviation='WES',
                                              roster_url='https://athletics.wesleyan.edu/sports/baseball/roster/2026')

    def test_actual_calendar_school_name_host_conflict_is_rejected_before_fetch(self):
        raw, metadata = read_capture(ROOT / MANIFEST['calendar_capture'])
        games = parse_calendar_json(raw, conference_slug='liberty', source_url='https://libertyleagueathletics.com',
                                    start=dt.date(2026, 1, 1), end=dt.date(2026, 12, 31))
        game = next(game for game in games if game['source_event_id'] == 'liberty:baseball:67921')
        self.assertEqual(game['away_team_name'], 'Wheaton (Mass.)')
        self.assertIn('athletics.wesleyan.edu', game['away_source']['athletics_url'])
        with patch('league.management.commands.scrape_stats.fetch_source', side_effect=AssertionError('Should reject before fetching')):
            with self.assertRaisesMessage(TeamIdentityConflict, 'conflicts with athletics host'):
                read_game(game, {'sport': 'baseball', 'capture_dir': None, 'refresh': False})
        parsed = {kind: {game['away_team_name']: []} for kind in ('hitting', 'pitching')}
        with self.assertRaises(TeamIdentityConflict):
            prepare_game_logs(parsed, game_date=game['date'], sport='baseball', imported_teams=set(),
                              team_sources={game['away_team_name']: game['away_source']})

    def test_unverified_legacy_display_still_defers_to_official_host(self):
        RealTeam.objects.create(name='Wheaton old display', abbreviation='XOLD', aliases=['Legacy Wheaton'])
        self.assertEqual(resolve_team('Legacy Wheaton', sport='baseball', athletics_url='https://wheatoncollegelyons.com'), self.wheaton)

