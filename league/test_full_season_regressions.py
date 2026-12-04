"""Actual source formats found by complete 2026 feed audits."""
import datetime as dt
import json
from pathlib import Path

from django.test import SimpleTestCase

from league.published_totals import compare_published_totals
from league.sources import SourceError, parse_boxscore, read_capture


ROOT = Path(__file__).parent / 'source_fixtures' / 'full_season_regressions2026'


class FullSeasonFormatTests(SimpleTestCase):
    def test_surname_period_initial_pitching_change_uses_exact_game_staff(self):
        case = next(case for case in json.loads((ROOT / 'manifest.json').read_text())['cases'] if case['event'] == 'cciw:baseball:89320')
        raw, metadata = read_capture(ROOT / case['capture'])
        options = {'teams': case['teams'], 'sport': 'baseball', 'game_date': dt.date.fromisoformat(case['date'])}
        parsed = parse_boxscore(raw, **options)
        self.assertEqual([row['outs'] for records in parsed['pitching'].values() for row in records
                          if row['first_name'] == 'Jameson' and row['last_name'] == 'Quinn'], [3])
        with self.assertRaisesMessage(SourceError, 'Cannot attribute a pitching change'):
            parse_boxscore(raw.replace(b'Quinn. J.', b'Quinn. Q.'), **options)
        self.assertIn(b'Van treeck,', raw)
        with self.assertRaisesMessage(SourceError, 'Cannot attribute a pitching change'):
            parse_boxscore(raw.replace(b'Van treeck,', b'Unknown surname,'), **options)

    def test_official_school_displays_preserve_wrong_opponent_rejection(self):
        cases = json.loads((ROOT / 'manifest.json').read_text())['cases'][1:]
        for case in cases:
            with self.subTest(event=case['event']):
                raw, metadata = read_capture(ROOT / case['capture'])
                options = {'teams': case['teams'], 'sport': case.get('sport', 'baseball'), 'game_date': dt.date.fromisoformat(case['date'])}
                if case.get('expected_error'):
                    with self.assertRaisesMessage(SourceError, case['expected_error']):
                        parse_boxscore(raw, **options)
                else:
                    compare_published_totals(raw, parse_boxscore(raw, **options))

    def test_comma_separated_pitching_initial_resolves_the_complete_game_staff(self):
        case = json.loads((ROOT / 'manifest.json').read_text())['cases'][0]
        raw, metadata = read_capture(ROOT / case['capture'])
        parsed = parse_boxscore(raw, teams=case['teams'], sport='baseball', game_date=dt.date.fromisoformat(case['date']))
        collins = [record for record in parsed['pitching']['Johns Hopkins']
                   if record['first_name'] == 'Kieren' and record['last_name'] == 'Collins']
        self.assertEqual(len(collins), 1)
        self.assertEqual((collins[0]['outs'], collins[0]['hr']), (6, 0))
        compare_published_totals(raw, parsed)
        with self.assertRaisesMessage(SourceError, 'Cannot attribute a pitching change'):
            parse_boxscore(raw.replace(b'K, Collins', b'Q, Collins'), teams=case['teams'], sport='baseball',
                           game_date=dt.date.fromisoformat(case['date']))
