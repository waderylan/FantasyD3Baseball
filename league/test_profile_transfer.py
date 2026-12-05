import datetime as dt
from decimal import Decimal
import io
import json
from pathlib import Path
import tempfile

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from competition.models import League, RosterEntry, Team
from league.models import Conference, ConferenceMembership, Player, PlayerProfile, RealTeam


class PlayerProfileTransferTests(TestCase):
    def setUp(self):
        self.conference = Conference.objects.create(name='Conference', slug='profile-transfer')
        self.school = RealTeam.objects.create(name='School', abbreviation='SRC', sport='baseball', conference=self.conference)
        self.membership = ConferenceMembership.objects.create(conference=self.conference, team=self.school,
            season=2026, sport='baseball')
        self.player = Player.objects.create(first_name='Pat', last_name='Athlete', real_team=self.school,
            season=2026, source_id='42', position='IF')
        self.evidence = {'height_inches': {'source_url': 'https://school.example/roster/2026',
            'source_sha256': 'a' * 64, 'season': 2026, 'raw_value': '6-0.5',
            'retrieved_at': '2026-12-05T01:02:03+00:00'}}
        self.profile = PlayerProfile.objects.create(player=self.player, height_inches=Decimal('72.50'),
            weight_lbs=Decimal('185.25'), hometown='Ewa Beach, Hawai\u2019i', roster_position='SS / 2B',
            high_school='Central High School', bio='Public athlete biography.', source_url='https://school.example/roster/2026',
            source_sha256='a' * 64, source_fields=self.evidence,
            retrieved_at=dt.datetime(2026, 12, 5, 1, 2, 3, tzinfo=dt.timezone.utc))

    def export(self, path, season=2026):
        options = {'output': str(path), 'stdout': io.StringIO()}
        if season is not None:
            options['season'] = season
        call_command('dump_scraper_fixture', **options)
        return json.loads(path.read_text(encoding='utf-8'))

    def test_roundtrip_uses_player_natural_identity_preserves_private_ownership_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'catalog.json'
            records = self.export(path)
            profile_record = next(row for row in records if row['model'] == 'league.playerprofile')
            fields = profile_record['fields']
            self.assertEqual(fields['player'], ['SRC', 'baseball', 2026, '42', 'Pat', 'Athlete'])
            self.assertEqual(fields['height_inches'], '72.50')
            self.assertEqual(fields['high_school'], 'Central High School')
            self.assertEqual(fields['source_fields'], self.evidence)
            self.assertTrue(all(row['model'].startswith('league.') and 'pk' not in row for row in records))
            self.assertGreater(records.index(profile_record), next(i for i, row in enumerate(records)
                if row['model'] == 'league.player'))
            old_profile_id = self.profile.pk
            self.profile.delete()
            self.player.delete()
            self.membership.delete()
            self.school.delete()
            self.conference.delete()
            other_conference = Conference.objects.create(name='Unrelated', slug='unrelated')
            other_school = RealTeam.objects.create(name='Unrelated', abbreviation='OTHER', conference=other_conference)
            other_player = Player.objects.create(first_name='Other', last_name='Athlete', real_team=other_school,
                season=2026, source_id='99', position='OF')
            other_profile = PlayerProfile.objects.create(pk=old_profile_id, player=other_player, hometown='Keep unrelated')
            conference = Conference.objects.create(name='Conference', slug='profile-transfer')
            school = RealTeam.objects.create(name='School', abbreviation='SRC', sport='baseball', conference=conference)
            ConferenceMembership.objects.create(team=school, conference=conference, season=2026, sport='baseball')
            player = Player.objects.create(first_name='Patrick', last_name='Athlete', real_team=school,
                season=2026, source_id='42', position='IF')
            profile = PlayerProfile.objects.create(player=player, hometown='Needs refresh')
            stable_player_id, stable_profile_id = player.pk, profile.pk
            owner = get_user_model().objects.create_user(username='private-owner')
            league = League.objects.create(name='Private', season=2026, commissioner=owner)
            team = Team.objects.create(league=league, owner=owner, name='Private team')
            entry = RosterEntry.objects.create(league=league, team=team, player=player, slot_type='IF', slot_number=1)
            for _ in range(2):
                call_command('loaddata', str(path), stdout=io.StringIO())
            player.refresh_from_db()
            profile.refresh_from_db()
            entry.refresh_from_db()
            other_profile.refresh_from_db()
            self.assertEqual((player.pk, profile.pk, entry.player_id),
                             (stable_player_id, stable_profile_id, stable_player_id))
            self.assertEqual((profile.height_inches, profile.weight_lbs), (Decimal('72.50'), Decimal('185.25')))
            self.assertEqual(profile.source_fields, self.evidence)
            self.assertEqual(profile.high_school, 'Central High School')
            self.assertEqual(profile.retrieved_at, dt.datetime(2026, 12, 5, 1, 2, 3, tzinfo=dt.timezone.utc))
            self.assertEqual((profile.hometown, profile.roster_position, profile.bio),
                             ('Ewa Beach, Hawai\u2019i', 'SS / 2B', 'Public athlete biography.'))
            self.assertEqual(other_profile.hometown, 'Keep unrelated')
            self.assertEqual((Player.objects.count(), PlayerProfile.objects.count(), RosterEntry.objects.count()), (2, 2, 1))

    def test_export_omits_other_seasons_samples_and_profiles_without_verified_annual_membership(self):
        future = Player.objects.create(first_name='Future', last_name='Athlete', real_team=self.school,
            season=2027, source_id='2027', position='OF')
        ConferenceMembership.objects.create(team=self.school, conference=self.conference, season=2027, sport='baseball')
        PlayerProfile.objects.create(player=future, hometown='Future only')
        sample = Conference.objects.create(name='Sample', slug='profile-sample', is_sample=True)
        for code, current_conference, annual_conference in [('DEMO', sample, self.conference),
                ('ANNUALDEMO', self.conference, sample), ('ORPHAN', self.conference, None)]:
            school = RealTeam.objects.create(name=code, abbreviation=code, conference=current_conference)
            if annual_conference:
                ConferenceMembership.objects.create(team=school, conference=annual_conference, season=2026, sport='baseball')
            player = Player.objects.create(first_name=code, last_name='Athlete', real_team=school,
                season=2026, source_id=code, position='IF')
            PlayerProfile.objects.create(player=player, hometown='Excluded')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'catalog.json'
            records = self.export(path)
            profiles = [row for row in records if row['model'] == 'league.playerprofile']
            self.assertEqual(len(profiles), 1)
            self.assertEqual(profiles[0]['fields']['player'][0], 'SRC')
            records = self.export(path, season=None)
            profiles = [row for row in records if row['model'] == 'league.playerprofile']
            self.assertEqual({row['fields']['player'][2] for row in profiles}, {2026, 2027})
