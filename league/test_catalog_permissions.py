import datetime as dt

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from competition.models import League
from league.models import (Coach, Conference, ConferenceMembership, HittingGameLog,
                           PitchingGameLog, Player, PlayerProfile, RealGame, RealTeam, ScheduledGame)


@override_settings(STORAGES={'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
                             'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}})
class CatalogAdminPermissionsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.commissioner = users.create_user(username='commissioner')
        cls.staff_commissioner = users.create_user(username='staff', is_staff=True)
        cls.meta = users.create_superuser(username='meta', password='test-password')
        for user in [cls.commissioner, cls.staff_commissioner]:
            League.objects.create(name=user.username, season=2026, commissioner=user)
            user.user_permissions.set(Permission.objects.filter(content_type__app_label='league'))
        conference = Conference.objects.create(name='Official', slug='official', website_url='https://example.edu/')
        home = RealTeam.objects.create(name='Home', abbreviation='HOME')
        away = RealTeam.objects.create(name='Away', abbreviation='AWAY')
        membership = ConferenceMembership.objects.create(conference=conference, team=home, season=2026)
        player = Player.objects.create(first_name='Pat', last_name='Player', position='IF', real_team=home)
        game = RealGame.objects.create(date=dt.date(2026, 4, 1), home_team=home, away_team=away)
        cls.records = [conference, home, membership, player, PlayerProfile.objects.create(player=player), game,
                       HittingGameLog.objects.create(player=player, game=game),
                       PitchingGameLog.objects.create(player=player, game=game),
                       Coach.objects.create(first_name='Chris', last_name='Coach', real_team=home),
                       ScheduledGame.objects.create(date=game.date, away_team_name='Away',
                                                    home_team_name='Home', source_event_id='official-1')]

    def test_only_source_models_are_registered_from_legacy_app(self):
        registered = {model for model in admin.site._registry if model._meta.app_label == 'league'}
        self.assertEqual(registered, {type(record) for record in self.records})

    def test_commissioner_model_permissions_do_not_grant_catalog_access(self):
        factory = RequestFactory()
        for user in [self.commissioner, self.staff_commissioner]:
            request = factory.get('/admin/')
            request.user = user
            self.assertTrue(user.has_perm('league.change_player'))
            for record in self.records:
                catalog_admin = admin.site._registry[type(record)]
                with self.subTest(user=user.username, model=type(record).__name__):
                    self.assertFalse(catalog_admin.has_module_permission(request))
                    self.assertFalse(catalog_admin.has_view_permission(request, record))
                    self.assertFalse(catalog_admin.has_add_permission(request))
                    self.assertFalse(catalog_admin.has_change_permission(request, record))
                    self.assertFalse(catalog_admin.has_delete_permission(request, record))

    def test_staff_commissioner_cannot_reach_any_catalog_crud_route(self):
        self.client.force_login(self.staff_commissioner)
        for record in self.records:
            model_name = record._meta.model_name
            routes = [reverse(f'admin:league_{model_name}_changelist'),
                      reverse(f'admin:league_{model_name}_add'),
                      reverse(f'admin:league_{model_name}_change', args=[record.pk]),
                      reverse(f'admin:league_{model_name}_delete', args=[record.pk])]
            for route in routes:
                for method in ['get', 'post']:
                    with self.subTest(route=route, method=method):
                        response = getattr(self.client, method)(route)
                        self.assertEqual(response.status_code, 302)
                        self.assertIn('/admin/login/', response.url)

    def test_nonstaff_commissioner_is_redirected_before_catalog_access(self):
        self.client.force_login(self.commissioner)
        for record in self.records:
            for action in ['change', 'delete']:
                url = reverse(f'admin:league_{record._meta.model_name}_{action}', args=[record.pk])
                response = self.client.post(url, {'post': 'yes'})
                self.assertEqual(response.status_code, 302)
                self.assertIn('/admin/login/', response.url)
                self.assertTrue(type(record).objects.filter(pk=record.pk).exists())

    def test_meta_can_view_all_source_forms(self):
        self.client.force_login(self.meta)
        for record in self.records:
            for action in ['changelist', 'add', 'change']:
                args = [record.pk] if action == 'change' else []
                url = reverse(f'admin:league_{record._meta.model_name}_{action}', args=args)
                with self.subTest(url=url):
                    self.assertEqual(self.client.get(url).status_code, 200)

    def test_meta_can_create_update_and_delete_source_record(self):
        self.client.force_login(self.meta)
        data = {'name': 'Verified', 'slug': 'verified', 'website_url': 'https://example.edu/', 'adapter': 'sidearm'}
        response = self.client.post(reverse('admin:league_conference_add'), data)
        self.assertEqual(response.status_code, 302)
        record = Conference.objects.get(slug='verified')
        data['name'] = 'Verified renamed'
        response = self.client.post(reverse('admin:league_conference_change', args=[record.pk]), data)
        self.assertEqual(response.status_code, 302)
        record.refresh_from_db()
        self.assertEqual(record.name, 'Verified renamed')
        response = self.client.post(reverse('admin:league_conference_delete', args=[record.pk]), {'post': 'yes'})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Conference.objects.filter(pk=record.pk).exists())

    def test_catalog_forms_exclude_legacy_fantasy_ownership(self):
        request = RequestFactory().get('/admin/')
        request.user = self.meta
        for model in [Player, Coach]:
            fields = admin.site._registry[model].get_form(request).base_fields
            self.assertNotIn('fantasy_team', fields)
            self.assertNotIn('fantasy_team_since', fields)
