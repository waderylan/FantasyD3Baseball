import datetime as dt
import json
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from league.catalog_discovery import standings_for_season
from league.catalog_sunyac import SUNYAC_CONFERENCES, SUNYAC_TEAM_ALIASES
from league.ingestion import discover_games
from league.presto_calendar import calendar_url, parse_presto_calendar, sunyac_members, sunyac_standings_for_season
from league.sources import SourceError, parse_roster, read_capture


ROOT = Path(__file__).parent / 'source_fixtures' / 'sunyac2026'


class SUNYACEvidenceTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manifest = json.loads((ROOT / 'manifest.json').read_text())
        cls.evidence = {key: read_capture(ROOT / value['capture'])[0] for key, value in cls.manifest['evidence'].items()}

    def parse(self, sport='baseball', content=None, errors=None, start=None, end=None):
        return parse_presto_calendar(content or self.evidence[sport + '_calendar'],
            conference_slug='sunyac', source_url=self.manifest['evidence'][sport + '_calendar']['url'],
            sport=sport, start=start or dt.date(2026, 1, 1), end=end or dt.date(2026, 12, 31), errors=errors)

    def test_independent_per_sport_membership_and_future_exclusions(self):
        for sport, evidence, expected in [('baseball', 'baseball_standings', 7), ('softball', 'softball_program', 10)]:
            with self.subTest(sport=sport):
                members = sunyac_members(self.evidence[evidence], season=2026, sport=sport)
                self.assertEqual(len(members), expected)
                self.assertFalse({'Alfred St.', 'Cobleskill', 'Delhi'} & {row['label'] for row in members})
                with self.assertRaises(SourceError):
                    sunyac_members(self.evidence[evidence], season=2027, sport=sport)
        with self.assertRaisesMessage(SourceError, 'reviewed official game-program PDF'):
            sunyac_members(self.evidence['softball_standings_rejected'], season=2026, sport='softball')

    def test_program_and_explicit_native_schedule_agree_for_softball(self):
        def fetch(url, **kwargs):
            return self.evidence['softball_program' if url.endswith('.pdf') else 'softball_schedule']
        with patch('league.presto_calendar.fetch_source', side_effect=fetch):
            url, members = sunyac_standings_for_season(season=2026, sport='softball')
        self.assertTrue(url.endswith('.pdf'))
        self.assertEqual(len(members), 10)
        with patch('league.presto_calendar.fetch_source', side_effect=lambda url, **kwargs: self.evidence['softball_program'] if url.endswith('.pdf') else self.evidence['softball_schedule'].replace(b'SUNYAC', b'OTHER')):
            with self.assertRaisesMessage(SourceError, 'disagree'):
                sunyac_standings_for_season(season=2026, sport='softball')

    def test_all_seventeen_actual_rosters_replay_for_491_players(self):
        self.assertEqual(len(self.manifest['rosters']), 17)
        counts = Counter()
        for row in self.manifest['rosters']:
            with self.subTest(name=row['name'], sport=row['sport']):
                content, metadata = read_capture(ROOT / row['capture'])
                records = parse_roster(content, source_url=row['url'], season=2026, sport=row['sport'])
                self.assertEqual(len(records), row['players'])
                counts[row['sport']] += len(records)
        self.assertEqual(counts, {'baseball': 290, 'softball': 201})

    def test_complete_calendar_counts_scores_and_native_ids(self):
        expected = {'baseball': {'FINAL': 188, 'CANCELLED': 25, 'POSTPONED': 15},
                    'softball': {'FINAL': 271, 'CANCELLED': 26, 'POSTPONED': 10, 'UPCOMING': 10, 'IN_PROGRESS': 1}}
        for sport in ('baseball', 'softball'):
            with self.subTest(sport=sport):
                errors = []
                games = self.parse(sport, errors=errors)
                self.assertEqual(errors, [])
                self.assertEqual(Counter(game['status'] for game in games), expected[sport])
                self.assertEqual(len({game['source_event_id'] for game in games}), len(games))
                self.assertTrue(all(game['source_details']['publisher'] == 'presto' for game in games))
                for game in games:
                    if game['status'] == 'FINAL':
                        self.assertIsInstance(game['away_score'], int)
                        self.assertIsInstance(game['home_score'], int)
                doubleheaders = [game for game in games if game['game_number'] == 2]
                self.assertGreater(len(doubleheaders), 50)

    def test_requested_date_window_preserves_doubleheader_ordinals(self):
        all_games = self.parse()
        day = dt.date(2026, 4, 18)
        day_games = self.parse(start=day, end=day)
        self.assertEqual(day_games, [game for game in all_games if game['date'] == day])
        self.assertEqual(Counter(game['game_number'] for game in day_games), {1: 3, 2: 2})

    def test_future_year_sport_and_empty_payload_fail_closed(self):
        for args in [{'start': dt.date(2027, 1, 1), 'end': dt.date(2027, 12, 31)}, {'sport': 'softball', 'content': self.evidence['baseball_calendar']}, {'content': b'<title>2026 Baseball Schedule</title>'}]:
            with self.subTest(args=list(args)), self.assertRaises(SourceError):
                self.parse(**args)

    def test_native_duplicate_conflicts_quarantine_entire_event(self):
        soup = BeautifulSoup(self.evidence['baseball_calendar'], 'html.parser')
        first = soup.select_one('tr.event-row')
        identity = first['data-event-id']
        duplicate = BeautifulSoup(str(first), 'html.parser').select_one('tr.event-row')
        duplicate.select_one('td.awayteam .result').string = '999'
        first.parent.append(duplicate)
        errors = []
        games = self.parse(content=str(soup).encode(), errors=errors)
        self.assertEqual(len(errors), 1)
        self.assertFalse(any(game['source_details']['event_id'] == identity for game in games))

    def test_malformed_final_score_is_not_zero(self):
        soup = BeautifulSoup(self.evidence['baseball_calendar'], 'html.parser')
        first = soup.select_one('tr.event-row')
        first.select_one('td.hometeam .result').string = '-'
        with self.assertRaisesMessage(SourceError, 'Malformed published'):
            self.parse(content=str(soup).encode())

    def test_discover_games_uses_existing_live_path_with_presto_branch(self):
        row = SUNYAC_CONFERENCES['sunyac']
        conference = SimpleNamespace(adapter='presto', slug='sunyac', **{key: row[key] for key in ['calendar_url', 'softball_calendar_url']})
        with patch('league.ingestion.fetch_source', return_value=self.evidence['baseball_calendar']) as fetch:
            games = discover_games(conference, sport='baseball', start=dt.date(2026, 1, 1), end=dt.date(2026, 12, 31))
        self.assertEqual(len(games), 228)
        self.assertEqual(fetch.call_args.args[0], 'https://sunyacsports.com/sports/bsb/2025-26/schedule')

    def test_membership_bridge_is_guarded_to_reviewed_conference(self):
        conference = SimpleNamespace(adapter='presto', slug='sunyac')
        with patch('league.presto_calendar.fetch_source', return_value=self.evidence['baseball_standings']):
            _, members = standings_for_season(conference, season=2026, sport='baseball')
        self.assertEqual(len(members), 7)
        conference.slug = 'unknown'
        with self.assertRaisesMessage(SourceError, 'No reviewed Presto'):
            standings_for_season(conference, season=2026, sport='baseball')
