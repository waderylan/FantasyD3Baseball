"""Real native Presto games retain source identity, all scoring fields and outs."""
import datetime as dt
from decimal import Decimal
import json
from pathlib import Path

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from competition.models import default_scoring
from competition.scoring import hitting_points
from league.ingestion import validate_game_totals
from league.presto_boxscore import _people
from league.published_totals import compare_published_totals
from league.sources import SourceError, parse_boxscore, read_capture


ROOT = Path(__file__).parent / 'source_fixtures' / 'presto_box2026'
MANIFEST = json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8'))


def body(case):
    return read_capture(ROOT / case['capture'])[0]


def parsed(case, content=None, **kwargs):
    return parse_boxscore(body(case) if content is None else content, teams=kwargs.get('teams', case['teams']),
        game_date=kwargs.get('game_date', dt.date.fromisoformat(case['expected']['date'])),
        sport=kwargs.get('sport', case['sport']))


class NativePrestoBoxscoreTests(SimpleTestCase):
    def test_ten_actual_games_across_three_conferences_match_calendar_and_independent_totals(self):
        self.assertEqual(len(MANIFEST['cases']), 10)
        self.assertEqual({case['conference'] for case in MANIFEST['cases']}, {'sunyac', 'northwest', 'cne'})
        self.assertEqual({case['sport'] for case in MANIFEST['cases']}, {'baseball', 'softball'})
        for case in MANIFEST['cases']:
            with self.subTest(url=case['url']):
                result = parsed(case)
                game = {**case['expected'], 'date': dt.date.fromisoformat(case['expected']['date'])}
                validate_game_totals(result, game)
                self.assertEqual(compare_published_totals(body(case), result), case['published'])
                self.assertEqual(sum(map(len, result['hitting'].values())), case['hitting'])
                self.assertEqual(sum(map(len, result['pitching'].values())), case['pitching'])
                self.assertEqual({team: sum(row['hbp'] for row in rows) for team, rows in result['hitting'].items()}, case['hbp'])

    def test_both_doubleheaders_keep_their_distinct_native_payloads_and_integer_outs(self):
        for sport, names in [('baseball', {'Oswego', 'Case Western Reserve'}), ('softball', {'Plattsburgh', 'Middlebury'})]:
            cases = [case for case in MANIFEST['cases'] if case['sport'] == sport and set(case['teams']) == names]
            self.assertEqual(len(cases), 2)
            self.assertEqual({case['expected']['game_number'] for case in cases}, {1, 2})
            self.assertNotEqual(cases[0]['capture'], cases[1]['capture'])
            for case in cases:
                result = parsed(case)
                self.assertTrue(all(isinstance(row['outs'], int) for rows in result['pitching'].values() for row in rows))
            self.assertNotEqual(parsed(cases[0]), parsed(cases[1]))

    def test_hit_by_pitch_is_credited_from_named_plays_and_checked_against_pitching_notes(self):
        case = MANIFEST['cases'][0]
        self.assertIn('20260219_ecl7', case['url'])
        result = parsed(case)
        players = {(row['first_name'], row['last_name']): row for row in result['hitting']['Cortland']}
        self.assertEqual(players['JJ', 'DeLawder']['hbp'], 1)
        self.assertEqual(players['Nick', 'Vendola']['hbp'], 1)
        weights = {key: Decimal(value) for key, value in default_scoring().items()}
        from types import SimpleNamespace
        self.assertEqual(hitting_points(SimpleNamespace(**players['JJ', 'DeLawder']), weights), Decimal('9'))

    def test_softball_template_and_dp_positions_preserve_actual_player_names(self):
        for case in MANIFEST['cases']:
            if case['sport'] != 'softball':
                continue
            result = parsed(case)
            self.assertFalse(any(row['first_name'].lower() in {'dp', 'flex'} for rows in result['hitting'].values() for row in rows))
        case = next(case for case in MANIFEST['cases'] if case['conference'] == 'cne' and case['sport'] == 'softball')
        self.assertTrue(any(row['first_name'] == 'Abby' and row['last_name'] == 'McClaflin' for rows in parsed(case)['hitting'].values() for row in rows))

    def test_wrong_requested_context_and_conflicting_canonical_game_links_fail(self):
        case = MANIFEST['cases'][0]
        for context in [dict(sport='softball'), dict(game_date=dt.date(2027, 2, 19)),
                        dict(teams={'Unrelated school': [], 'Marietta': []})]:
            with self.subTest(context=context), self.assertRaises(SourceError):
                parsed(case, **context)
        document = BeautifulSoup(body(case), 'html.parser')
        document.select_one('meta[name="twitter:url"]')['content'] = case['url'].replace('20260219', '20260220')
        with self.assertRaises(SourceError):
            parsed(case, str(document))

    def test_missing_athlete_identity_and_malformed_innings_are_rejected(self):
        case = MANIFEST['cases'][0]
        document = BeautifulSoup(body(case), 'html.parser')
        table = next(table for table in document.select('table') if table.caption and 'Batters' in table.caption.get_text())
        table.select_one('tbody tr').find(['th', 'td']).clear()
        with self.assertRaises(SourceError):
            parsed(case, str(document))
        document = BeautifulSoup(body(case), 'html.parser')
        table = next(table for table in document.select('table') if table.caption and 'Pitchers' in table.caption.get_text())
        table.select_one('tbody tr').find_all(['th', 'td'], recursive=False)[1].string = '3.3'
        with self.assertRaises(SourceError):
            parsed(case, str(document))

    def test_stat_notes_support_named_commas_and_suffixes_without_resolving_ambiguous_initials(self):
        players = [{'first_name': 'John', 'last_name': 'Smith Jr.'}, {'first_name': 'Sam', 'last_name': "O'Neil"}]
        self.assertEqual(_people("Smith Jr., John (2), Sam O'Neil", players), {0: 2, 1: 1})
        ambiguous = [{'first_name': 'Jack', 'last_name': 'Smith'}, {'first_name': 'John', 'last_name': 'Smith'}]
        with self.assertRaises(SourceError):
            _people('J. Smith', ambiguous)
