import copy
from decimal import Decimal

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase

from league.management.commands.sync_rosters import store_roster
from league.models import Conference, Player, PlayerProfile, RealTeam
from league.profile_storage import store_player_profile
from league.sources import SourceError


class PlayerProfileStorageTests(TestCase):
    def setUp(self):
        self.conference = Conference.objects.create(name='Test', slug='test', website_url='https://conference.example')
        self.team = RealTeam.objects.create(name='School', abbreviation='TEST', sport='baseball',
            conference=self.conference, roster_url='https://athletics.example/sports/baseball/roster/{season}')
        self.player = Player.objects.create(first_name='Alex', last_name='Smith', real_team=self.team,
            season=2026, source_id='123', source_url='https://athletics.example/sports/baseball/roster/alex-smith/123', position='IF')

    def profile(self, **fields):
        values = {'height_inches': '72.50', 'weight_lbs': '185', 'hometown': 'Claremont, Calif.',
                  'high_school': 'Central High School', 'roster_position': 'SS / 2B', 'bio': 'Played baseball at Central High School.'}
        values.update(fields)
        evidence = {field: {'source_url': self.player.source_url, 'source_sha256': 'a' * 64,
                            'season': 2026, 'raw_value': str(value)}
                    for field, value in values.items() if value not in ('', None)}
        return {**values, 'source_url': self.player.source_url, 'source_sha256': 'a' * 64,
                'source_fields': evidence, 'retrieved_at': '2026-12-05T04:00:00+00:00'}

    def test_profile_rerun_retains_id_missing_values_and_identity(self):
        profile = store_player_profile(self.player, self.profile())
        original_id = profile.pk
        updated = store_player_profile(self.player, self.profile(height_inches=None, weight_lbs='', hometown='Orange, Calif.', high_school='', bio=''))
        self.assertEqual(updated.pk, original_id)
        self.assertEqual(updated.height_inches, Decimal('72.50'))
        self.assertEqual(updated.weight_lbs, Decimal('185'))
        self.assertEqual(updated.bio, 'Played baseball at Central High School.')
        self.assertEqual(updated.hometown, 'Orange, Calif.')
        self.assertEqual(updated.high_school, 'Central High School')
        self.assertEqual(updated.source_fields['height_inches']['raw_value'], '72.50')
        self.player.refresh_from_db()
        self.assertEqual((self.player.source_id, self.player.position), ('123', 'IF'))
        self.assertEqual(Player.objects.count(), 1)

    def test_all_empty_profile_does_not_create_a_row(self):
        self.assertIsNone(store_player_profile(self.player, {}))
        self.assertFalse(PlayerProfile.objects.exists())

    def test_high_school_preserves_published_name_and_requires_matching_season_evidence(self):
        saved = store_player_profile(self.player, self.profile(high_school=' Central\n\t High School '))
        self.assertEqual(saved.high_school, 'Central High School')
        self.assertEqual(saved.source_fields['high_school']['raw_value'], ' Central\n\t High School ')
        for key, value in [('season', 2027), ('source_url', 'https://other-school.example/roster')]:
            bad = self.profile(high_school='Other')
            bad['source_fields']['high_school'][key] = value
            with self.assertRaises(SourceError):
                store_player_profile(self.player, bad)
        with self.assertRaises(SourceError):
            store_player_profile(self.player, self.profile(high_school='x' * 201))
        saved.refresh_from_db()
        self.assertEqual(saved.high_school, 'Central High School')

    def school_update(self, school='Plainfield South HS'):
        return self.profile(height_inches=None, weight_lbs='', hometown='', roster_position='', bio='', high_school=school)

    def test_identical_source_repair_clears_only_proven_empty_combined_hometown(self):
        for hometown in ['/', '/ Plainfield South HS']:
            with self.subTest(hometown=hometown):
                stored = store_player_profile(self.player, self.profile(hometown=hometown, high_school=''))
                stored_id = stored.pk
                saved = store_player_profile(self.player, self.school_update())
                self.assertEqual(saved.pk, stored_id)
                self.assertEqual(saved.hometown, '')
                self.assertNotIn('hometown', saved.source_fields)
                self.assertEqual(saved.high_school, 'Plainfield South HS')
                self.assertEqual(saved.bio, 'Played baseball at Central High School.')
                self.assertEqual(saved.height_inches, Decimal('72.50'))
                self.assertIn('height_inches', saved.source_fields)

    def test_hometown_repair_requires_unchanged_hash_url_and_exact_old_raw_evidence(self):
        for changed in ['hash', 'url', 'raw_value', 'old_season']:
            with self.subTest(changed=changed):
                stored = store_player_profile(self.player, self.profile(hometown='/ Plainfield South HS', high_school=''))
                update = self.school_update()
                if changed == 'hash':
                    update['source_fields']['high_school']['source_sha256'] = 'b' * 64
                elif changed == 'url':
                    update['source_fields']['high_school']['source_url'] = 'https://athletics.example/sports/baseball/roster/2026'
                else:
                    evidence = copy.deepcopy(stored.source_fields)
                    evidence['hometown']['raw_value' if changed == 'raw_value' else 'season'] = 'other raw value' if changed == 'raw_value' else 2025
                    PlayerProfile.objects.filter(pk=stored.pk).update(source_fields=evidence)
                saved = store_player_profile(self.player, update)
                self.assertEqual(saved.hometown, '/ Plainfield South HS')
                self.assertIn('hometown', saved.source_fields)

    def test_missing_town_still_preserves_valid_towns_and_unproven_school_suffixes(self):
        for hometown in ['Albany, N.Y.', '/ Different School', '/ Plainfield South HS Annex']:
            with self.subTest(hometown=hometown):
                store_player_profile(self.player, self.profile(hometown=hometown))
                saved = store_player_profile(self.player, self.school_update())
                self.assertEqual(saved.hometown, hometown)
                self.assertIn('hometown', saved.source_fields)

    def test_invalid_update_cannot_trigger_hometown_repair(self):
        stored = store_player_profile(self.player, self.profile(hometown='/', high_school=''))
        update = self.school_update()
        update['source_fields']['high_school']['season'] = 2027
        with self.assertRaises(SourceError):
            store_player_profile(self.player, update)
        stored.refresh_from_db()
        self.assertEqual(stored.hometown, '/')
        self.assertIn('hometown', stored.source_fields)

    def test_rejects_wrong_season_sport_unverified_evidence_and_nonfinite_values(self):
        cases = []
        for key, value in [('season', 2027), ('sport', 'softball'), ('retrieved_at', 'bad'),
                           ('retrieved_at', '2026-12-01T12:00:00'), ('height_inches', 'NaN'),
                           ('weight_lbs', 'Infinity'), ('height_inches', '1'), ('weight_lbs', True)]:
            cases.append({**self.profile(), key: value})
        for key, value in [('season', 2027), ('source_url', 'https://other-school.example/roster'),
                           ('source_sha256', 'bad'), ('raw_value', '')]:
            item = self.profile()
            item['source_fields']['height_inches'][key] = value
            cases.append(item)
        for case in cases:
            with self.subTest(case=case), self.assertRaises(SourceError):
                store_player_profile(self.player, case)
        self.assertFalse(PlayerProfile.objects.exists())

    def test_roster_and_all_profile_updates_roll_back_together(self):
        first = {'first_name': 'Alex', 'last_name': 'Smith', 'season': 2026, 'source_id': '123',
                 'source_url': self.player.source_url, 'photo_url': '', 'position': 'OF',
                 'profile': self.profile()}
        bad = copy.deepcopy(first)
        bad.update(first_name='New', last_name='Athlete', source_id='456')
        bad['profile']['source_fields']['height_inches']['season'] = 2027
        with self.assertRaises(SourceError):
            store_roster(self.team, [first, bad])
        self.player.refresh_from_db()
        self.assertEqual(self.player.position, 'IF')
        self.assertEqual(Player.objects.count(), 1)
        self.assertFalse(PlayerProfile.objects.exists())

    def test_metadata_is_season_scoped_even_when_source_id_is_reused(self):
        future = Player.objects.create(first_name='Alex', last_name='Smith', real_team=self.team,
            season=2027, source_id='123', source_url=self.player.source_url, position='IF')
        store_player_profile(self.player, self.profile())
        self.assertFalse(PlayerProfile.objects.filter(player=future).exists())

    def test_profile_admin_rejects_staff_and_ordinary_users_with_model_permissions(self):
        model_admin = admin.site._registry[PlayerProfile]
        request = RequestFactory().get('/admin/league/playerprofile/')
        for staff, superuser, expected in [(False, False, False), (True, False, False), (True, True, True)]:
            request.user = get_user_model()(username='operator', is_active=True, is_staff=staff, is_superuser=superuser)
            self.assertEqual(model_admin.has_change_permission(request), expected)
            self.assertEqual(model_admin.has_view_permission(request), expected)
