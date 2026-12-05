"""Actual official hitting/pitching contradictions must remain quarantined."""
import datetime as dt
import json
from pathlib import Path

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from league.published_totals import published_totals
from league.sources import SourceError, parse_boxscore, read_capture


ROOT = Path(__file__).parent / 'source_fixtures' / 'sciac_hit_conflict2026'
MANIFEST = json.loads((ROOT / 'manifest.json').read_text())


class SciacPublishedHitConflictTests(SimpleTestCase):
    def test_official_published_totals_and_player_rows_disagree_before_ingestion(self):
        digests = set()
        for source in MANIFEST['boxscores']:
            raw, metadata = read_capture(ROOT / source['capture'])
            digests.add(metadata['sha256'])
            with self.subTest(url=source['url']):
                totals = published_totals(raw)
                batting = next(row for row in totals['hitting'] if row['runs'] == 4)
                pitching = next(row for row in totals['pitching'] if row['runs'] == 4)
                self.assertEqual((batting['ab'], batting['hits']), (25, 6))
                self.assertEqual(pitching['hits'], 8)
                soup = BeautifulSoup(raw, 'html.parser')
                tables = {table.caption.get_text(' ', strip=True): table for table in soup.select('table') if table.caption}
                for caption, expected_hits, expected_ab in [
                    ('Bethesda University 4', 6, 25), ('Caltech - Pitching Stats', 8, 28),
                ]:
                    table = tables[caption]
                    headers = [cell.get_text(' ', strip=True) for cell in table.select('thead tr')[-1].find_all('th')]
                    players = []
                    for row in table.select('tbody tr'):
                        cells = row.find_all(['td', 'th'], recursive=False)
                        if cells and not any(cell.get_text(' ', strip=True) == 'Totals' for cell in cells):
                            players.append(cells)
                    self.assertEqual(sum(int(cells[headers.index('H')].get_text()) for cells in players), expected_hits)
                    self.assertEqual(sum(int(cells[headers.index('AB')].get_text()) for cells in players), expected_ab)
                    if caption == 'Caltech - Pitching Stats':
                        self.assertEqual([int(cells[headers.index('H')].get_text()) for cells in players], [7, 1])
        # HTTP/HTTPS school URLs deliver the same body; the conference proxy is
        # a second rendering of that contradiction, not an independent scorer.
        self.assertEqual(len(digests), 2)

    def test_primary_and_verified_school_alternatives_reject_without_guessing_a_hit_total(self):
        game = MANIFEST['game']
        self.assertEqual((game['date'], game['game_number'], game['away_score'], game['home_score']),
                         ('2026-01-31', 2, 13, 4))
        teams = {game[side + '_team_name']: game[side + '_source']['aliases'] for side in ('away', 'home')}
        for source in MANIFEST['boxscores']:
            with self.subTest(url=source['url']):
                raw, _ = read_capture(ROOT / source['capture'])
                with self.assertRaisesRegex(SourceError, 'Bethesda University of California batting hits differ'):
                    parse_boxscore(raw, teams=teams, game_date=dt.date(2026, 1, 31), sport='baseball')
        self.assertEqual(MANIFEST['actual_import_outcome']['status'], 'error')
        self.assertFalse(MANIFEST['actual_import_outcome']['parsed'])
        self.assertFalse(MANIFEST['actual_import_outcome']['identity_validated'])
