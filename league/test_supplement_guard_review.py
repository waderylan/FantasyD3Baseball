"""Independent command regressions for same-year foreign source redirects."""
import hashlib
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from .management.commands.audit_roster_sources import Command as RosterAudit
from .models import Conference, ConferenceMembership, Player, RealTeam
from .roster_supplements import parse_stat_identities
from .sources import canonical_url, capture_source, read_capture


class SupplementGuardReviewTests(TestCase):
    def setUp(self):
        conference = Conference.objects.create(name='NESCAC review', slug='nescac')
        self.team = RealTeam.objects.create(name='Trinity College (Conn.)', abbreviation='TRICT',
            roster_url='https://bantamsports.com/sports/baseball/roster/2026')
        ConferenceMembership.objects.create(conference=conference, team=self.team, season=2026, sport='baseball')
        root = Path(__file__).parent / 'source_fixtures' / 'player_aliases2026'
        manifest = json.loads((root / 'manifest.json').read_text())
        self.url = 'https://bantamsports.com/sports/baseball/stats/2026'
        self.body, _ = read_capture(root / manifest['captures'][self.url]['metadata'])

    def cache(self, directory, requested, final, body):
        metadata = capture_source(body, url=final, directory=directory, compress=True)
        filename = Path(directory) / ('url-' + hashlib.sha256(canonical_url(requested).encode()).hexdigest() + '.index.json')
        filename.write_text(json.dumps({'metadata': metadata['metadata_file'], 'requested_url': canonical_url(requested),
            'final_url': canonical_url(final)}), encoding='utf-8')

    def options(self, directory):
        return {'season': 2026, 'sport': 'baseball', 'conference': ['nescac'], 'team': ['TRICT'],
            'capture_dir': directory, 'report': str(Path(directory) / 'report.json'), 'stdout': io.StringIO(), 'stderr': io.StringIO()}

    def test_valid_year_foreign_statistics_cannot_populate_the_catalog(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, {'FANTASY_SOURCE_OFFLINE': '1'}), \
                patch('socket.getaddrinfo', side_effect=AssertionError('Audit attempted DNS')):
            for suffix in ('stats/2026', 'stats?year=2026', 'stats'):
                requested = 'https://bantamsports.com/sports/baseball/' + suffix
                self.cache(directory, requested, 'https://foreign.example.edu/sports/baseball/stats/2026', self.body)
            with self.assertRaises(CommandError):
                call_command('sync_roster_supplements', allow_unknown_positions=True, **self.options(directory))
            report = json.loads((Path(directory) / 'report.json').read_text())
        self.assertFalse(Player.objects.exists())
        self.assertIn('outside verified institution hosts', report['sources'][0]['error'])

    def test_foreign_biography_never_supplies_position_but_verified_played_identity_can_remain_unknown(self):
        identities = parse_stat_identities(self.body, source_url=self.url, athletics_url=self.team.roster_url, season=2026, sport='baseball')['identities']
        jordan = next(row for row in identities if row['source_id'] == '14234')
        for row in identities:
            if row is not jordan:
                Player.objects.create(real_team=self.team, season=2026, source_id=row['source_id'],
                    first_name=row['first_name'], last_name=row['last_name'], position='IF')
        foreign_bio = b'<title>2026 Baseball Roster</title><h2 class="sidearm-roster-player-heading"><span class="sidearm-roster-player-name">Jordan Meirowitz</span></h2><div class="sidearm-roster-player-fields"><span class="sidearm-roster-player-field-label">Position</span><span>Pitcher</span></div>'
        with TemporaryDirectory() as directory, patch.dict(os.environ, {'FANTASY_SOURCE_OFFLINE': '1'}):
            self.cache(directory, self.url, self.url, self.body)
            self.cache(directory, jordan['source_url'], 'https://foreign.example.edu/sports/baseball/roster/jordan/14234', foreign_bio)
            with self.assertRaises(CommandError):
                call_command('sync_roster_supplements', **self.options(directory))
            self.assertEqual(Player.objects.count(), 31)
            call_command('sync_roster_supplements', dry_run=True, allow_unknown_positions=True, **self.options(directory))
            self.assertEqual(Player.objects.count(), 31)
            call_command('sync_roster_supplements', allow_unknown_positions=True, **self.options(directory))
        player = Player.objects.get(real_team=self.team, source_id='14234')
        self.assertEqual((player.position, player.source_url), ('UNK', jordan['source_url']))
        self.assertEqual(Player.objects.count(), 32)

    def test_read_only_roster_audit_rechecks_host_after_discovery(self):
        foreign_roster = b'<h1>2026 Baseball Roster</h1><table><thead><tr><th>Name</th><th>Pos.</th></tr></thead><tbody><tr><td><a href="/sports/baseball/roster/another-player/1">Another Player</a></td><td>P</td></tr></tbody></table>'
        with TemporaryDirectory() as directory, patch.dict(os.environ, {'FANTASY_SOURCE_OFFLINE': '1'}), \
                patch('league.management.commands.audit_roster_sources.discover_roster_source', return_value={'url': self.team.roster_url}):
            self.cache(directory, self.team.roster_url, 'https://foreign.example.edu/sports/baseball/roster/2026', foreign_roster)
            report = RosterAudit()._audit(('nescac', 'baseball', self.team.name, self.team.abbreviation, 'bantamsports.com'),
                {'season': 2026, 'capture_dir': directory, 'refresh': False, 'allow_unknown_positions': True})
        self.assertEqual(report['status'], 'blocked')
        self.assertIn('outside verified institution hosts', report['primary_error'])
        self.assertFalse(Player.objects.exists())
