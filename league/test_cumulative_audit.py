"""Published season totals retain exact conference, season, and campus scope."""
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from league.cumulative_audit import resolve_cumulative_team
from league.management.commands.restore_source_cache import restore_cache
from league.models import Conference, ConferenceMembership, RealTeam
from league.sources import SourceError, parse_season_totals, read_capture


FIXTURES = Path(__file__).parent / 'source_fixtures' / 'cumulative2026'
MANIFEST = json.loads((FIXTURES / 'manifest.json').read_text(encoding='utf-8'))


class CumulativeConferenceScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('setup_catalog', season=2026, sport='all', stdout=io.StringIO())

    def conference(self, slug):
        return Conference.objects.get(slug=slug)

    def test_wheaton_campuses_resolve_only_within_their_annual_conference(self):
        for sport in ('baseball', 'softball'):
            for slug, expected in [('cciw', 'CCIWHEATON'), ('newmac', 'WHEATONMA')]:
                with self.subTest(sport=sport, conference=slug):
                    team = resolve_cumulative_team('Wheaton', conference=self.conference(slug), sport=sport, season=2026)
                    self.assertEqual(team.abbreviation, expected)

    def test_explicit_other_campus_and_wrong_season_are_rejected(self):
        for name, slug, season in [('Wheaton (Mass.)', 'cciw', 2026), ('Wheaton', 'cciw', 2025),
                                   ('Wheaton', 'wiac', 2026)]:
            with self.subTest(name=name, conference=slug, season=season), self.assertRaises(SourceError):
                resolve_cumulative_team(name, conference=self.conference(slug), sport='baseball', season=season)

    def test_existing_school_host_alias_resolves_stout_without_geographic_folding(self):
        team = resolve_cumulative_team('Wis.-Stout', conference=self.conference('wiac'), sport='softball', season=2026)
        self.assertEqual(team.abbreviation, 'WIAST')
        with self.assertRaises(SourceError):
            resolve_cumulative_team('Wis.-Stout (Mass.)', conference=self.conference('wiac'), sport='softball', season=2026)

    def test_duplicate_aliases_within_one_membership_set_remain_ambiguous(self):
        team = RealTeam.objects.create(name='Separate campus', abbreviation='EXTRA', sport='baseball', aliases=['Wheaton'])
        ConferenceMembership.objects.create(conference=self.conference('cciw'), team=team, sport='baseball', season=2026)
        with self.assertRaises(SourceError):
            resolve_cumulative_team('Wheaton', conference=self.conference('cciw'), sport='baseball', season=2026)

    def test_all_twenty_captured_sources_cover_exactly_the_193_annual_memberships(self):
        self.assertEqual(len(MANIFEST['sources']), 20)
        checked = 0
        for source in MANIFEST['sources']:
            with self.subTest(conference=source['conference'], sport=source['sport']):
                pointer = MANIFEST['captures'][source['requested_url']]
                content, metadata = read_capture(FIXTURES / pointer['metadata'])
                self.assertEqual(metadata['url'], pointer['final_url'])
                published = parse_season_totals(content, season=2026, sport=source['sport'])
                conference = self.conference(source['conference'])
                expected = set(ConferenceMembership.objects.filter(conference=conference, season=2026,
                    sport=source['sport']).values_list('team_id', flat=True))
                actual = {resolve_cumulative_team(name, conference=conference, season=2026, sport=source['sport']).pk
                          for name in published['hitting']}
                self.assertEqual(actual, expected)
                self.assertEqual(len(published['hitting']), len(expected))
                checked += len(expected)
        self.assertEqual(checked, 193)

    def test_actual_augustana_cumulative_values_and_outs(self):
        source = next(row for row in MANIFEST['sources'] if row['conference'] == 'cciw' and row['sport'] == 'baseball')
        content, _ = read_capture(FIXTURES / MANIFEST['captures'][source['requested_url']]['metadata'])
        parsed = parse_season_totals(content, season=2026, sport='baseball')
        self.assertEqual({key: parsed['hitting']['Augustana'][key] for key in ('games', 'ab', 'hits', 'sb', 'cs')},
                         {'games': 44, 'ab': 1534, 'hits': 495, 'sb': 96, 'cs': 15})
        self.assertEqual(parsed['pitching']['Augustana']['outs'], 372 * 3 + 1)
        for season, sport in [(2025, 'baseball'), (2026, 'softball')]:
            with self.assertRaises(SourceError):parse_season_totals(content, season=season, sport=sport)

    def test_command_compares_every_cciw_program_and_reports_empty_imports_as_differences(self):
        with TemporaryDirectory() as temporary:
            cache = Path(temporary) / 'cache'
            restore_cache(FIXTURES / 'manifest.json', cache)
            report = Path(temporary) / 'reports' / 'comparison.json'
            with self.assertRaises(CommandError):
                call_command('backtest_season', season=2026, sport='baseball', conference=['cciw'],
                             capture_dir=str(cache), report=str(report), stdout=io.StringIO())
            data = json.loads(report.read_text())
            self.assertEqual(len(data['conferences'][0]['teams']), 9)
            self.assertTrue(all(team['differences'] for team in data['conferences'][0]['teams']))
            self.assertEqual(data['conferences'][0]['status'], 'failed')
