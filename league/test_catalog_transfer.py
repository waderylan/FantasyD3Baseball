"""Catalog transfers preserve identities when database primary keys differ."""
import io
import json
import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from competition.models import League, RosterEntry, Team
from .models import Conference, ConferenceMembership, Player, RealTeam


class CatalogTransferTests(TestCase):
    def program(self, slug, code, *, source_id='42', first='Pat', ids=(None, None, None, None)):
        conference = Conference.objects.create(id=ids[0], slug=slug, name=slug, website_url='https://example.edu')
        school = RealTeam.objects.create(id=ids[1], name=slug + ' School', abbreviation=code, sport='baseball', conference=conference)
        membership = ConferenceMembership.objects.create(id=ids[2], conference=conference, team=school, season=2026, sport='baseball')
        player = Player.objects.create(id=ids[3], real_team=school, season=2026, source_id=source_id,
            first_name=first, last_name='Athlete', position='IF', photo_url='https://example.edu/photo.jpg')
        return conference, school, membership, player

    def export(self, path):
        call_command('dump_scraper_fixture', output=str(path), season=2026, stdout=io.StringIO())

    def test_different_primary_keys_preserve_other_catalog_and_private_ownership(self):
        source = self.program('source', 'SRC')
        old_ids = tuple(obj.pk for obj in source)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'catalog.json'
            self.export(path)
            records = json.loads(path.read_text())
            self.assertTrue(all('pk' not in record for record in records))
            for obj in reversed(source):
                obj.delete()
            # Occupy every exported numeric PK with unrelated target records.
            self.program('unrelated', 'OTHER', ids=old_ids)
            target = self.program('source', 'SRC', first='Patrick')
            user = get_user_model().objects.create_user(username='transfer-owner')
            league = League.objects.create(name='Private league', season=2026, commissioner=user)
            team = Team.objects.create(league=league, owner=user, name='Private team')
            entry = RosterEntry.objects.create(league=league, team=team, player=target[3], slot_type='IF', slot_number=1)
            target_ids = tuple(obj.pk for obj in target)
            call_command('loaddata', str(path), stdout=io.StringIO())
            for obj, pk in zip(target, target_ids):
                obj.refresh_from_db()
                self.assertEqual(obj.pk, pk)
            entry.refresh_from_db()
            self.assertEqual(entry.player_id, target[3].pk)
            self.assertEqual(target[3].first_name, 'Pat')
            self.assertEqual(RealTeam.objects.get(pk=old_ids[1]).abbreviation, 'OTHER')
            self.assertEqual(Player.objects.get(pk=old_ids[3]).real_team.abbreviation, 'OTHER')
            self.assertEqual(Player.objects.count(), 2)

    def test_source_identity_attaches_to_unique_unsourced_historical_player(self):
        conference, school, membership, player = self.program('source', 'SRC')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'catalog.json'
            self.export(path)
            player.source_id = ''
            player.save(update_fields=['source_id'])
            call_command('loaddata', str(path), stdout=io.StringIO())
            player.refresh_from_db()
            self.assertEqual(player.source_id, '42')
            self.assertEqual(Player.objects.count(), 1)

    def test_ambiguous_unsourced_identity_refuses_export(self):
        _, school, _, player = self.program('source', 'SRC', source_id='')
        Player.objects.create(real_team=school, season=2026, source_id='',
            first_name=player.first_name, last_name=player.last_name, position='OF')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'catalog.json'
            with self.assertRaisesMessage(CommandError, 'Ambiguous'):
                self.export(path)
            self.assertFalse(path.exists())
