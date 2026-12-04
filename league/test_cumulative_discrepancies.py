"""Captured publishers disagree; preserve each source's actual numbers."""
import datetime as dt
import json
from pathlib import Path

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from league.sources import parse_boxscore, read_capture


ROOT = Path(__file__).parent / 'source_fixtures' / 'cumulative_discrepancies2026'
MANIFEST = json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8'))


class CapturedCumulativeDiscrepancyTests(SimpleTestCase):
    def content(self, url):
        pointer = MANIFEST['captures'][url]
        body, metadata = read_capture(ROOT / pointer['metadata'])
        self.assertEqual(metadata['url'], pointer['final_url'])
        return body

    def test_imported_values_are_explicit_in_the_complete_conference_boxes(self):
        self.assertEqual(len(MANIFEST['cases']), 6)
        for case in MANIFEST['cases']:
            with self.subTest(team=case['team'], date=case['date']):
                parsed = parse_boxscore(self.content(case['source_url']), teams=case['teams'],
                    game_date=dt.date.fromisoformat(case['date']), sport=case['sport'])
                records = parsed[case['kind']][case['canonical_team']]
                for difference in case['differences']:
                    self.assertEqual(sum(row[difference['stat']] for row in records), difference['imported'])

    def test_school_season_rows_publish_the_different_values_for_the_same_results(self):
        columns = {'er': 'ER', 'hits': 'H', 'sb': 'SB'}
        for case in MANIFEST['cases']:
            with self.subTest(team=case['team'], date=case['date']):
                soup = BeautifulSoup(self.content(case['school_stats_url']), 'html.parser')
                self.assertIn('2026', soup.title.get_text())
                self.assertIn(case['sport'].title(), soup.title.get_text())
                caption = 'Game By Game Pitching' if case['kind'] == 'pitching' else 'Game By Game Results'
                tables = [table for table in soup.select('table') if table.caption
                          and table.caption.get_text(' ', strip=True) == caption]
                self.assertEqual(len(tables), 1)
                rows = []
                for row in tables[0].select('tbody tr'):
                    cells = row.find_all(['td', 'th'], recursive=False)
                    date = dt.datetime.strptime(cells[0].get_text(strip=True), '%m/%d/%Y').date()
                    if (str(date) == case['date'] and cells[2].get_text(' ', strip=True) == case['opponent']
                            and cells[4].get_text(strip=True) == '-'.join(map(str, case['score']))):
                        rows.append(row)
                self.assertEqual(len(rows), 1)
                for difference in case['differences']:
                    cell = rows[0].find(attrs={'data-label': columns[difference['stat']]})
                    self.assertEqual(int(cell.get_text(strip=True)), difference['school_game_row'])
                    self.assertNotEqual(difference['imported'], difference['school_game_row'])

    def test_four_cross_conference_games_have_internally_valid_but_different_hit_versions(self):
        self.assertEqual(len(MANIFEST['cross_publisher_cases']), 4)
        for case in MANIFEST['cross_publisher_cases']:
            with self.subTest(date=case['date'], home=case['home']):
                self.assertEqual(len(case['sources']), 2)
                versions = []
                for source in case['sources']:
                    parsed = parse_boxscore(self.content(source['url']), teams=source['teams'],
                        game_date=dt.date.fromisoformat(case['date']), sport=case['sport'])
                    actual = {team: {kind: sum(row['hits'] for row in parsed[kind][team])
                                    for kind in ('hitting', 'pitching')} for team in source['teams']}
                    self.assertEqual(actual, source['published_hits'])
                    first, second = actual.values()
                    self.assertEqual(first['hitting'], second['pitching'])
                    self.assertEqual(second['hitting'], first['pitching'])
                    versions.append(sorted(value['hitting'] for value in actual.values()))
                self.assertNotEqual(versions[0], versions[1])
