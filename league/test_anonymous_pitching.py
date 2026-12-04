"""Anonymous play-feed changes cannot receive inferred home runs allowed."""
import datetime
import json
from pathlib import Path

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from league.published_totals import compare_published_totals
from league.sources import SourceError, _player_name, parse_boxscore, read_capture


class AnonymousPitchingTests(SimpleTestCase):
    root = Path(__file__).parent / 'source_fixtures' / 'anonymous_pitching2026'

    def test_typographic_apostrophe_keeps_the_given_initial_and_full_surname(self):
        self.assertEqual(_player_name('<td>J.O\u2019Neill</td>'), ('J', 'O\u2019Neill'))

    def test_unicode_inning_separators_preserve_actual_home_run_attribution(self):
        case = json.loads((self.root / 'manifest.json').read_text())['cases'][0]
        raw, _ = read_capture(self.root / case['capture'])
        for separator in ('\u2013', '\u2014'):
            with self.subTest(separator=separator):
                soup = BeautifulSoup(raw, 'html.parser')
                changed = 0
                for caption in soup.select('caption'):
                    text = caption.get_text(' ', strip=True)
                    if ' - Top of ' in text or ' - Bottom of ' in text:
                        caption.clear()
                        caption.append(text.replace(' - ', f' {separator} '))
                        changed += 1
                self.assertGreater(changed, 0)
                parsed = parse_boxscore(str(soup), teams=case['teams'], sport=case['sport'],
                    game_date=datetime.date.fromisoformat(case['date']))
                actual = {team: [{field: player[field] for field in ('first_name', 'last_name', 'hr')}
                                for player in players] for team, players in parsed['pitching'].items()}
                self.assertEqual(actual, case['expected_pitcher_hr'])

    def test_actual_baseball_and_softball_boxes_preserve_verified_pitcher_home_runs(self):
        cases = json.loads((self.root / 'manifest.json').read_text())['cases']
        self.assertEqual(len(cases), 3)
        for case in cases:
            with self.subTest(event=case['event']):
                raw, _ = read_capture(self.root / case['capture'])
                parsed = parse_boxscore(raw, teams=case['teams'], sport=case['sport'],
                    game_date=datetime.date.fromisoformat(case['date']))
                compare_published_totals(raw, parsed)
                actual = {team: [{field: player[field] for field in ('first_name', 'last_name', 'hr')}
                                for player in players] for team, players in parsed['pitching'].items()}
                self.assertEqual(actual, case['expected_pitcher_hr'])

    def test_a_home_run_after_an_anonymous_pitching_change_remains_rejected(self):
        case = json.loads((self.root / 'manifest.json').read_text())['cases'][0]
        raw, _ = read_capture(self.root / case['capture'])
        soup = BeautifulSoup(raw, 'html.parser')
        changed = 0
        for cell in soup.select('tbody tr > td:first-child, tbody tr > th:first-child'):
            if cell.get_text(' ', strip=True).startswith('/ to p for '):
                cell.append(' Batter homered.')
                changed += 1
        self.assertGreater(changed, 0)
        with self.assertRaisesMessage(SourceError, 'home run follows an unidentified pitching change'):
            parse_boxscore(str(soup), teams=case['teams'], sport=case['sport'],
                game_date=datetime.date.fromisoformat(case['date']))
