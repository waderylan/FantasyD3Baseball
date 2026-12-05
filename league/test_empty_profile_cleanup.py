"""Delete proven delimiter-only metadata, never athlete identities or valid facts."""
import copy
import hashlib
import io
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase

from league.models import Conference, ConferenceMembership, Player, PlayerProfile, RealTeam
from league.profile_storage import store_player_profile
from league.sources import SourceError
from league.test_player_profiles import BIO_URL, ROSTER, URL


class EmptyProfileCleanupTests(TestCase):
    def setUp(self):
        self.conference = Conference.objects.create(name='Official', slug='official')
        self.school = RealTeam.objects.create(name='School', abbreviation='SCHOOL', sport='baseball',
            conference=self.conference, roster_url='https://athletics.example.edu/sports/baseball/roster/{season}')
        ConferenceMembership.objects.create(team=self.school, conference=self.conference, season=2026, sport='baseball')
        self.player = Player.objects.create(first_name='Alex', last_name='Test', source_id='123', source_url=BIO_URL,
            season=2026, real_team=self.school, position='P')
        self.empty_roster = ROSTER.replace(b'RHP/1B', b'').replace(b'6-2 / 205 lbs', b'').replace(b'Albany, N.Y. / Central', b' / ')
        self.digest = hashlib.sha256(self.empty_roster).hexdigest()
        self.snapshot = {'source_url': URL, 'source_sha256': self.digest, 'source_fields': {}}

    def placeholder(self, **fields):
        return PlayerProfile.objects.create(player=self.player, hometown='/', source_url=URL,
            source_sha256=self.digest, source_fields={'hometown': {'source_url': URL,
                'source_sha256': self.digest, 'season': 2026, 'raw_value': '/'}}, **fields)

    def test_identical_empty_snapshot_removes_only_placeholder_and_keeps_player_id(self):
        stored = self.placeholder()
        player_id = self.player.pk
        self.assertIsNone(store_player_profile(self.player, self.snapshot))
        self.assertFalse(PlayerProfile.objects.filter(pk=stored.pk).exists())
        self.assertEqual(Player.objects.get(pk=player_id).source_id, '123')
        self.assertIsNone(store_player_profile(self.player, self.snapshot))
        self.assertFalse(PlayerProfile.objects.exists())

    def test_other_facts_and_unproven_empty_source_cannot_remove_profile(self):
        for case in ['valid town', 'other fact', 'extra evidence', 'raw mismatch', 'year mismatch',
                     'changed hash', 'changed URL', 'untrusted URL', 'invalid hash', 'invalid season']:
            with self.subTest(case=case):
                stored = self.placeholder()
                snapshot = copy.deepcopy(self.snapshot)
                if case == 'valid town':
                    stored.hometown = 'Albany, N.Y.'
                elif case == 'other fact':
                    stored.high_school = 'Central'
                elif case == 'extra evidence':
                    stored.source_fields['bio'] = {'raw_value': 'Historical evidence retained'}
                elif case == 'raw mismatch':
                    stored.source_fields['hometown']['raw_value'] = 'Different'
                elif case == 'year mismatch':
                    stored.source_fields['hometown']['season'] = 2025
                elif case == 'changed hash':
                    snapshot['source_sha256'] = 'b' * 64
                elif case == 'changed URL':
                    snapshot['source_url'] = BIO_URL
                elif case == 'untrusted URL':
                    snapshot['source_url'] = 'https://other-school.example/roster/2026'
                elif case == 'invalid hash':
                    snapshot['source_sha256'] = 'invalid'
                else:
                    snapshot['season'] = 2027
                stored.save()
                if case == 'invalid season':
                    with self.assertRaises(SourceError):
                        store_player_profile(self.player, snapshot)
                else:
                    self.assertIsNone(store_player_profile(self.player, snapshot))
                self.assertTrue(PlayerProfile.objects.filter(pk=stored.pk).exists())
                stored.delete()

    def test_command_reports_nonempty_upserts_and_empty_placeholder_removal_separately(self):
        self.placeholder()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'profiles.json'
            args = ['--season', '2026', '--sport', 'baseball', '--conference', 'official', '--report', str(path)]
            with patch('league.management.commands.sync_player_profiles.fetch_source', return_value=self.empty_roster):
                call_command('sync_player_profiles', *args, stdout=io.StringIO())
                self.assertTrue(PlayerProfile.objects.exists())
                report = json.loads(path.read_text())
                self.assertEqual((report['profiles_written'], report['profiles_removed']), (0, 0))
                call_command('sync_player_profiles', *args, '--apply', stdout=io.StringIO())
                report = json.loads(path.read_text())
                self.assertEqual((report['sources'][0]['profiles_found'], report['profiles_written'], report['profiles_removed']), (0, 0, 1))
                self.assertEqual(sum(report['field_counts'].values()), 0)
                self.assertFalse(PlayerProfile.objects.exists())
                call_command('sync_player_profiles', *args, '--apply', stdout=io.StringIO())
                report = json.loads(path.read_text())
                self.assertEqual((report['profiles_written'], report['profiles_removed']), (0, 0))
            with patch('league.management.commands.sync_player_profiles.fetch_source', return_value=ROSTER):
                call_command('sync_player_profiles', *args, '--apply', stdout=io.StringIO())
                report = json.loads(path.read_text())
                self.assertEqual((report['sources'][0]['profiles_found'], report['profiles_written'], report['profiles_removed']), (1, 1, 0))
                self.assertEqual(PlayerProfile.objects.get().high_school, 'Central')
            self.assertEqual(Player.objects.count(), 1)
