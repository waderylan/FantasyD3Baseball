"""Spring roster years come from one authoritative heading, not a year prefix."""
import json
import re
from pathlib import Path

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from league.sources import SourceError, parse_roster, read_capture, roster_season_matches

ROOT = Path(__file__).parent / 'source_fixtures'


class RosterSeasonRangeTests(SimpleTestCase):
    def roster(self, heading):
        return '<h1>' + heading + '</h1><table><thead><tr><th>Name</th><th>Pos.</th></tr></thead><tbody><tr><td><a href="/roster/a-player/1">A Player</a></td><td>P</td></tr></tbody></table>'

    def test_short_and_full_ranges_use_the_spring_ending_year_for_both_sports(self):
        for sport in ('baseball', 'softball'):
            for label in ('2025-26', '2025-2026'):
                raw = self.roster(f'{label} School {sport} Roster')
                self.assertEqual(len(parse_roster(raw, source_url='https://school.example/roster', season=2026, sport=sport)), 1)
            for label in ('2026-27', '2026-2027'):
                raw = self.roster(f'{label} School {sport} Roster')
                with self.assertRaisesMessage(SourceError, 'does not identify a 2026'):
                    parse_roster(raw, source_url='https://school.example/roster', season=2026, sport=sport)
                self.assertEqual(len(parse_roster(raw, source_url='https://school.example/roster', season=2027, sport=sport)), 1)

    def test_separate_headings_and_unrelated_news_cannot_authorize_a_roster_year(self):
        for heading in ('<h1>Softball Roster</h1><h2>2026 News</h2>',
                        '<h1>2026 Baseball Roster</h1><h2>Softball</h2>',
                        '<h1>2026 News</h1><h2>Softball Roster</h2>',
                        '<h2>2026 Softball Roster Announced</h2>'):
            self.assertFalse(roster_season_matches(BeautifulSoup(heading, 'html.parser'), season=2026, sport='softball'))
        raw = '<h1>2026 Softball Roster</h1><h2>News: 2027 Softball Roster Announced</h2>'
        self.assertTrue(roster_season_matches(BeautifulSoup(raw, 'html.parser'), season=2026, sport='softball'))
        raw = '<title>2026 Baseball Roster - School</title><h1>2027 Baseball Roster</h1>'
        self.assertFalse(roster_season_matches(BeautifulSoup(raw, 'html.parser'), season=2026, sport='baseball'))

    def test_actual_laverne_current_redirect_cannot_supply_the_previous_season(self):
        directory = ROOT / 'roster_season_ranges2026'
        case = json.loads((directory / 'manifest.json').read_text())['case']
        raw, metadata = read_capture(directory / case['metadata'])
        with self.assertRaisesMessage(SourceError, 'does not identify a 2026 softball roster'):
            parse_roster(raw, source_url=case['requested_url'], season=2026, sport='softball')
        players = parse_roster(raw, source_url=metadata['url'], season=2027, sport='softball')
        self.assertEqual(len(players), 20)

    def test_all_191_previously_captured_roster_headings_retain_their_2026_identity(self):
        directory = ROOT / 'roster_audit2026'
        manifest = json.loads((directory / 'manifest.json').read_text())
        checked = 0
        for source in manifest['audit']['sources']:
            if source['status'] == 'blocked':
                continue
            capture = manifest['captures'][source['url']]
            body, _ = read_capture(directory / capture['metadata'])
            # Only heading tags matter here; keep this full-catalog season check
            # separate from each source's existing complete row-parser tests.
            headings = ''.join(match[0] for match in re.finditer(
                r'<(title|h1|h2|caption)\b[^>]*>.*?</\1\s*>', body.decode('utf-8', 'replace'), re.I | re.S))
            self.assertTrue(roster_season_matches(BeautifulSoup(headings, 'html.parser'), season=2026, sport=source['sport']), source['team'])
            checked += 1
        self.assertEqual(checked, 191)
