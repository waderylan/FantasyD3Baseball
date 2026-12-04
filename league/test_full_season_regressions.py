"""Actual source formats found by complete 2026 feed audits."""
import datetime as dt
import json
from pathlib import Path

from django.test import SimpleTestCase

from league.published_totals import compare_published_totals
from league.sources import SourceError, parse_boxscore, read_capture


ROOT = Path(__file__).parent / 'source_fixtures' / 'full_season_regressions2026'


class FullSeasonFormatTests(SimpleTestCase):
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
