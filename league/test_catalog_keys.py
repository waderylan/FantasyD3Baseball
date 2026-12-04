import io

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from .catalog_sources import conference_teams
from .models import Player, RealTeam


class CatalogKeyTests(TestCase):
    def test_adopted_program_keeps_database_identity_and_gets_canonical_export_key(self):
        name, canonical, _ = conference_teams('cciw', 'softball')[0]
        team = RealTeam.objects.create(name=name, abbreviation='XOLDER', sport='softball')
        player = Player.objects.create(first_name='Stable', last_name='Athlete', position='IF', real_team=team, season=2026)
        call_command('setup_catalog', season=2026, sport='softball', conference=['cciw'], stdout=io.StringIO())
        team.refresh_from_db()
        player.refresh_from_db()
        self.assertEqual(team.abbreviation, canonical)
        self.assertIn('XOLDER', team.aliases)
        self.assertEqual(player.real_team_id, team.pk)
        self.assertEqual(RealTeam.objects.filter(name=name, sport='softball').count(), 1)
        call_command('setup_catalog', season=2026, sport='softball', conference=['cciw'], stdout=io.StringIO())
        self.assertEqual(RealTeam.objects.get(pk=team.pk).abbreviation, canonical)

    def test_conflicting_canonical_identity_rolls_back_without_reassigning_records(self):
        name, canonical, _ = conference_teams('cciw', 'baseball')[0]
        old = RealTeam.objects.create(name=name, abbreviation='XOLDER')
        other = RealTeam.objects.create(name='Unrelated program', abbreviation=canonical)
        with self.assertRaises(CommandError):
            call_command('setup_catalog', season=2026, sport='baseball', conference=['cciw'], stdout=io.StringIO())
        self.assertEqual(RealTeam.objects.get(pk=old.pk).abbreviation, 'XOLDER')
        self.assertEqual(RealTeam.objects.get(pk=other.pk).name, 'Unrelated program')
