"""Independent malformed-source checks against a complete official native game."""
import datetime as dt
import json
import re
from pathlib import Path

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from league.sources import SourceError, parse_boxscore, read_capture


ROOT = Path(__file__).parent / 'source_fixtures' / 'presto_box2026'


def text(node):
    return ' '.join(node.get_text(' ', strip=True).split())


class IndependentPrestoReviewTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        manifest = json.loads((ROOT / 'manifest.json').read_text())
        cls.case = next(row for row in manifest['cases'] if '20260219_ecl7.xml' in row['url'])
        cls.content = read_capture(ROOT / cls.case['capture'])[0]

    def soup(self):
        return BeautifulSoup(self.content, 'html.parser')

    def parse(self, soup=None):
        return parse_boxscore(str(soup).encode() if soup is not None else self.content, teams=self.case['teams'],
            game_date=dt.date.fromisoformat(self.case['expected']['date']), sport=self.case['sport'])

    def test_original_has_two_verified_hbp_and_twenty_one_pitching_outs(self):
        parsed = self.parse()
        self.assertEqual(sum(row['hbp'] for rows in parsed['hitting'].values() for row in rows), 2)
        self.assertEqual(sum(row['outs'] for row in parsed['pitching']['Cortland']), 21)

    def test_missing_all_hbp_evidence_cannot_become_zero(self):
        soup = self.soup()
        for table in soup.select('.game-boxscore table'):
            if table.select('h3'):
                table.decompose()
        for label in soup.select('.stats-summary strong'):
            if text(label).rstrip(':') == 'HBP':
                values = label.find_next_sibling('span')
                if values:
                    values.decompose()
                label.decompose()
        with self.assertRaises(SourceError):
            self.parse(soup)

    def test_one_missing_played_half_is_incomplete_evidence(self):
        soup = self.soup()
        innings = [table for table in soup.select('.game-boxscore table') if table.select('h3')]
        self.assertGreater(len(innings), 1)
        innings[0].decompose()
        with self.assertRaises(SourceError):
            self.parse(soup)

    def test_agreeing_pitcher_rows_and_total_still_need_valid_completed_innings(self):
        soup = self.soup()
        changes = []
        for table in soup.select('.game-boxscore table'):
            if table.caption and text(table.caption) == 'Cortland Pitchers':
                headers = [text(node).upper() for node in table.select('thead tr:last-child th')]
                column = headers.index('IP')
                for row in table.select('tbody tr, tfoot tr'):
                    cells = row.find_all(['th', 'td'], recursive=False)
                    if len(cells) == len(headers) and text(cells[column]) in {'3.2', '7.0'}:
                        old = text(cells[column])
                        cells[column].string = {'3.2': '3.1', '7.0': '6.2'}[old]
                        changes.append(old)
        self.assertCountEqual(changes, ['3.2', '7.0'])
        with self.assertRaises(SourceError):
            self.parse(soup)

    def test_explicit_conflicting_document_title_is_rejected(self):
        for title in ['2027 Baseball Box Score', '2026 Softball Box Score', '2027 Softball Box Score']:
            with self.subTest(title=title):
                soup = self.soup()
                soup.title.string = title
                with self.assertRaises(SourceError):
                    self.parse(soup)

    def test_native_fragment_cannot_replace_the_document_context(self):
        soup = self.soup()
        native = soup.select_one('.game-boxscore')
        with self.assertRaises(SourceError):
            self.parse(native)

    def test_pitch_play_attribution_requires_the_correct_inning_half(self):
        soup = self.soup()
        heading = next(node for node in soup.select('.game-boxscore table h3') if 'Top of' in text(node))
        heading.string = text(heading).replace('Top of', 'Bottom of')
        with self.assertRaises(SourceError):
            self.parse(soup)

    def test_hit_by_pitch_cannot_create_an_unknown_athlete(self):
        soup = self.soup()
        cell = next(node for node in soup.select('.game-boxscore td.text') if re.search(r'\bhit by pitch\b', text(node), re.I))
        cell.string = re.sub(r'^.+?(?=\s+hit by pitch\b)', 'Unlisted Athlete', text(cell), flags=re.I)
        with self.assertRaises(SourceError):
            self.parse(soup)

    def test_notes_reject_ambiguous_initials_and_repeated_athletes(self):
        from league.presto_boxscore import _people
        players = [{'first_name': 'Avery', 'last_name': 'Smith'}, {'first_name': 'Andrew', 'last_name': 'Smith'}]
        for note in ['A. Smith', 'Avery Smith, Avery Smith', 'Avery Smith (0)']:
            with self.subTest(note=note), self.assertRaises(SourceError):
                _people(note, players)
