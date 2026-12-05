"""Independent regressions for roster profile preview validation."""
import io
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from league.models import Conference, ConferenceMembership, Player, PlayerProfile, RealTeam
from league.player_profiles import enrich_roster_profiles


class ProfilePreviewValidationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.conference = Conference.objects.create(name='Official', slug='official')
        cls.team = RealTeam.objects.create(name='School', abbreviation='SCHOOL', sport='baseball',
            conference=cls.conference, roster_url='https://school.example/sports/baseball/roster/{season}')
        ConferenceMembership.objects.create(team=cls.team, conference=cls.conference,
            season=2026, sport='baseball')
        cls.player = Player.objects.create(first_name='Alex', last_name='Smith', season=2026,
            real_team=cls.team, source_id='123', position='P',
            source_url='https://school.example/sports/baseball/roster/alex-smith/123')

    def prepared(self):
        content = f'''<h1>2026 Baseball Roster</h1><table><thead><tr>
            <th>Name</th><th>Pos.</th><th>Hometown</th></tr></thead><tbody><tr>
            <td><a href="{self.player.source_url}">Alex Smith</a></td><td>RHP</td>
            <td>Albany, N.Y.</td></tr></tbody></table>'''.encode()
        records = [{'pk': self.player.pk, 'first_name': 'Alex', 'last_name': 'Smith',
            'source_id': '123', 'source_url': self.player.source_url, 'season': 2026}]
        return content, enrich_roster_profiles(content, records,
            source_url=self.team.roster_url.format(season=2026), season=2026, sport='baseball')

    def test_preview_rejects_invalid_field_evidence_before_reporting_ready(self):
        for field, value in [('season', 2027), ('source_url', 'https://other-school.example/roster')]:
            with self.subTest(field=field), tempfile.TemporaryDirectory() as directory:
                content, prepared = self.prepared()
                prepared['records'][0]['profile']['source_fields']['hometown'][field] = value
                report = Path(directory) / 'preview.json'
                with patch('league.management.commands.sync_player_profiles.fetch_source', return_value=content), \
                     patch('league.management.commands.sync_player_profiles.enrich_roster_profiles', return_value=prepared):
                    with self.assertRaises(CommandError):
                        call_command('sync_player_profiles', season=2026, sport='baseball',
                            conference=['official'], report=str(report), stdout=io.StringIO(), stderr=io.StringIO())
                result = json.loads(report.read_text(encoding='utf-8'))
                self.assertEqual(result['failures'], 1)
                self.assertEqual(result['sources'][0]['status'], 'error')
                self.assertEqual(result['profiles_written'], 0)
                self.assertFalse(PlayerProfile.objects.exists())
                self.assertEqual(Player.objects.count(), 1)
