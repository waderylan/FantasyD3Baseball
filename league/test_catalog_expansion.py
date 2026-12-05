"""Offline regression evidence from six independently captured conferences."""
import datetime as dt
import json
from pathlib import Path
from urllib.parse import urlsplit
from unittest.mock import patch

from django.test import SimpleTestCase

from league.catalog_discovery import discover_roster_source, parse_standings
from league.catalog_expansion import (
    EXPANDED_CONFERENCES, EXPANSION_TEAM_ALIASES, EXPANSION_VERIFIED_SEASON,
)
from league.catalog_sources import CONFERENCES
from league.sources import (
    SourceError, calendar_api_url, canonical_url, normalize_name,
    parse_calendar_json, parse_roster, read_capture,
)


FIXTURE_ROOT = Path(__file__).parent / 'source_fixtures' / 'expansion2026'


class ExpandedConferenceEvidenceTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manifest = json.loads((FIXTURE_ROOT / 'manifest.json').read_text(encoding='utf-8'))

    def content(self, filename):
        return read_capture(FIXTURE_ROOT / filename)[0]

    def test_six_additional_conferences_have_independent_sport_memberships(self):
        self.assertEqual(EXPANSION_VERIFIED_SEASON, 2026)
        self.assertEqual(set(EXPANDED_CONFERENCES), {'odac', 'wiac', 'cciw', 'empire8', 'njac', 'littleeast'})
        cases = {(row['conference'], row['sport']) for row in self.manifest['cases']}
        self.assertEqual(cases, {(slug, sport) for slug in EXPANDED_CONFERENCES for sport in ('baseball', 'softball')})
        self.assertEqual(sum(len(row['teams']) for row in EXPANDED_CONFERENCES.values()), 56)
        self.assertEqual(sum(len(row['softball_teams']) for row in EXPANDED_CONFERENCES.values()), 59)
        odac = EXPANDED_CONFERENCES['odac']
        self.assertIn('Hampden-Sydney College', [row[0] for row in odac['teams']])
        self.assertNotIn('Hampden-Sydney College', [row[0] for row in odac['softball_teams']])
        self.assertIn('Sweet Briar College', [row[0] for row in odac['softball_teams']])
        self.assertNotIn('Sweet Briar College', [row[0] for row in odac['teams']])
        self.assertEqual(len(EXPANDED_CONFERENCES['empire8']['teams']), 9)
        self.assertEqual(len(EXPANDED_CONFERENCES['empire8']['softball_teams']), 12)

    def test_program_abbreviations_are_unique_across_bundled_registry(self):
        original = {slug: row for slug, row in CONFERENCES.items() if slug not in EXPANDED_CONFERENCES}
        for sport, key in [('baseball', 'teams'), ('softball', 'softball_teams')]:
            with self.subTest(sport=sport):
                seen = set()
                for row in original.values():
                    seen.update(team[1] for team in row['teams'])
                for row in EXPANDED_CONFERENCES.values():
                    for name, abbreviation, host in row[key]:
                        self.assertTrue(name)
                        self.assertLessEqual(len(abbreviation), 10)
                        self.assertNotIn(abbreviation, seen)
                        seen.add(abbreviation)
                        self.assertEqual(urlsplit('https://' + host).netloc, host)

    def test_registry_matches_every_official_standings_member(self):
        for case in self.manifest['cases']:
            with self.subTest(conference=case['conference'], sport=case['sport']):
                content = self.content(case['standings_capture'])
                members = parse_standings(content, source_url=case['standings_url'], season=2026, sport=case['sport'])
                self.assertEqual([row['label'] for row in members], case['members'])
                row = EXPANDED_CONFERENCES[case['conference']]
                programs = row['teams' if case['sport'] == 'baseball' else 'softball_teams']
                labels = {normalize_name(member['label']) for member in members}
                self.assertEqual(len(programs), len(labels))
                for name, abbreviation, host in programs:
                    variants = {normalize_name(value) for value in [name, *EXPANSION_TEAM_ALIASES[abbreviation]]}
                    self.assertEqual(len(labels & variants), 1, name)
                with self.assertRaises(SourceError):
                    parse_standings(content, source_url=case['standings_url'], season=2027, sport=case['sport'])

    def test_twelve_complete_calendars_replay_and_expose_official_school_hosts(self):
        start, end = dt.date(2026, 1, 1), dt.date(2026, 12, 31)
        rejected_events = {
            ('cciw', 'softball'): {'88185', '88186'},
            ('odac', 'softball'): {'161303', '161304', '161323', '164339', '164344'},
            ('littleeast', 'softball'): {'61615'},
        }
        reviewed_aliases = {('littleeast', 'baseball'): 1, ('littleeast', 'softball'): 2}
        for case in self.manifest['cases']:
            with self.subTest(conference=case['conference'], sport=case['sport']):
                api = calendar_api_url(self.content(case['calendar_capture']), calendar_url=case['calendar_url'], start=start, end=end)
                self.assertEqual(canonical_url(api), canonical_url(case['api_url']))
                errors = []
                games = parse_calendar_json(self.content(case['api_capture']), conference_slug=case['conference'],
                                            source_url=case['calendar_url'], sport=case['sport'], start=start, end=end,
                                            errors=errors)
                expected_rejections = rejected_events.get((case['conference'], case['sport']), set())
                self.assertEqual({str(error['source_id']) for error in errors}, expected_rejections)
                self.assertEqual(len(games) + len(errors) + reviewed_aliases.get(
                    (case['conference'], case['sport']), 0), case['expected_games'])
                self.assertTrue(all(game['sport'] == case['sport'] for game in games))
                hosts = {urlsplit(game[side + '_source']['athletics_url']).netloc.lower().removeprefix('www.')
                         for game in games for side in ('away', 'home')}
                row = EXPANDED_CONFERENCES[case['conference']]
                for name, _, host in row['teams' if case['sport'] == 'baseball' else 'softball_teams']:
                    self.assertIn(host.lower().removeprefix('www.'), hosts, name)

    def test_official_school_roster_autodiscovery_replays_for_both_sports_in_every_conference(self):
        for case in self.manifest['cases']:
            sample = case['sample_roster']
            content = self.content(sample['capture'])
            parts = urlsplit(sample['url'])
            athletics_url = f'{parts.scheme}://{parts.netloc}/'
            with self.subTest(conference=case['conference'], sport=case['sport']):
                def captured_fetch(url, **kwargs):
                    if canonical_url(url) != canonical_url(sample['url']):
                        raise SourceError('Unexpected source request during fixture replay.')
                    return content
                with patch('league.catalog_discovery.fetch_source', side_effect=captured_fetch):
                    discovered = discover_roster_source(athletics_url=athletics_url, existing_url='', season=2026, sport=case['sport'])
                self.assertEqual({key: discovered[key] for key in ('url', 'players', 'photos')},
                                 {key: sample[key] for key in ('url', 'players', 'photos')})
                self.assertIsInstance(discovered['logo_url'], str)
                with self.assertRaises(SourceError):
                    parse_roster(content, source_url=sample['url'], season=2027, sport=case['sport'])

    def test_live_roster_report_preserves_every_membership_and_unresolved_source(self):
        programs = self.manifest['programs']
        self.assertEqual(len(programs), 115)
        for case in self.manifest['cases']:
            checked = [row for row in programs if (row['conference'], row['sport']) == (case['conference'], case['sport'])]
            self.assertEqual({row['standings_label'] for row in checked}, set(case['members']))
        for program in programs:
            self.assertNotEqual(bool(program['roster']), bool(program['error']), program)
        self.assertTrue(any(row['error'] for row in programs))
