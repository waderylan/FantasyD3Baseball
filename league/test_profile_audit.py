import io
import json

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from league.models import Conference, ConferenceMembership, Player, PlayerProfile, RealTeam
from league.profile_storage import store_player_profile


class ProfileAuditTests(TestCase):
    def setUp(self):
        conference = Conference.objects.create(name='Conference', slug='test')
        team = RealTeam.objects.create(name='School', abbreviation='TEST', sport='softball',
            conference=conference, roster_url='https://school.example/sports/softball/roster/{season}')
        ConferenceMembership.objects.create(team=team, conference=conference, season=2026,
            sport='softball', source_url='https://conference.example/2026')
        self.player = Player.objects.create(first_name='Alex', last_name='Smith', real_team=team,
            season=2026, position='IF', source_id='1')
        self.profile = {'hometown': 'Albany, N.Y.', 'source_url': 'https://school.example/roster/2026',
            'source_sha256': 'a' * 64, 'source_fields': {'hometown': {
                'season': 2026, 'source_url': 'https://school.example/roster/2026',
                'source_sha256': 'a' * 64, 'raw_value': 'Albany, N.Y.'}}}

    def test_reports_missing_fields_as_coverage_without_writes(self):
        store_player_profile(self.player, self.profile)
        Player.objects.create(first_name='Other', last_name='Player', real_team=self.player.real_team,
            season=2026, position='OF', source_id='2')
        output = io.StringIO()
        before = list(PlayerProfile.objects.values())
        call_command('audit_player_profiles', season=2026, sport='softball', stdout=output)
        result = json.loads(output.getvalue())
        self.assertEqual(result['status'], 'passed')
        self.assertEqual(result['counts']['players'], 2)
        self.assertEqual(result['counts']['profiles'], 1)
        self.assertEqual(result['counts']['hometown'], 1)
        self.assertEqual(result['counts']['height_inches'], 0)
        self.assertEqual(before, list(PlayerProfile.objects.values()))

    def test_rejects_corrupted_evidence_and_excludes_other_seasons(self):
        stored = store_player_profile(self.player, self.profile)
        evidence = stored.source_fields
        evidence['hometown']['season'] = 2027
        PlayerProfile.objects.filter(pk=stored.pk).update(source_fields=evidence)
        output = io.StringIO()
        with self.assertRaises(CommandError):
            call_command('audit_player_profiles', season=2026, stdout=output)
        self.assertEqual(json.loads(output.getvalue())['error_count'], 1)
        output = io.StringIO()
        call_command('audit_player_profiles', season=2027, stdout=output)
        self.assertEqual(json.loads(output.getvalue())['counts']['players'], 0)
