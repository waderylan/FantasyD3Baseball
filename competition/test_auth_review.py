"""Regression coverage for public authentication and the global admin boundary."""
import datetime
from unittest.mock import patch

from django.contrib import admin
from django.contrib.auth import SESSION_KEY, get_user_model
from django.contrib.auth.models import AnonymousUser, Permission
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .auth import _key, account_name, reserve_attempt, reserve_registration
from .models import League, LoginThrottle


@override_settings(
    ALLOWED_HOSTS=['testserver'],
    PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'],
    STORAGES={'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
              'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}},
)
class AuthenticationReviewTests(TestCase):
    password = 'Private-auth-review-4519!'

    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.meta = users.create_superuser(username='meta', password=cls.password)
        cls.staff = users.create_user(username='staff', password=cls.password, is_staff=True)
        cls.staff.user_permissions.set(Permission.objects.all())
        cls.member = users.create_user(username='member', password=cls.password)
        cls.commissioner = users.create_user(username='commissioner', password=cls.password)
        cls.inactive = users.create_superuser(username='inactive', password=cls.password, is_active=False)
        cls.nonstaff_super = users.create_user(username='nonstaff', password=cls.password, is_superuser=True)
        cls.league = League.objects.create(name='Private auth review', commissioner=cls.commissioner, season=2026)

    def credentials(self, username='meta', password=None, **extra):
        return {'username': username, 'password': password or self.password, **extra}

    def test_every_registered_admin_model_rejects_nonmeta_gets_and_posts(self):
        routes = [reverse('admin:index'), reverse('admin:password_change'),
                  reverse('admin:autocomplete'), reverse('admin:jsi18n'), '/admin/auth/',
                  '/admin/unrecognized/', reverse('admin:auth_user_password_change', args=[self.meta.pk])]
        for model in admin.site._registry:
            prefix = f'admin:{model._meta.app_label}_{model._meta.model_name}'
            routes.extend(reverse(f'{prefix}_{action}') for action in ['changelist', 'add'])
            routes.extend(reverse(f'{prefix}_{action}', args=[self.meta.pk])
                          for action in ['change', 'delete', 'history'])
        for user in [None, self.member, self.commissioner, self.staff, self.inactive, self.nonstaff_super]:
            self.client.logout()
            if user:
                self.client.force_login(user)
            for route in routes:
                for method in ['get', 'post']:
                    with self.subTest(user=user, route=route, method=method):
                        response = getattr(self.client, method)(route)
                        self.assertEqual(response.status_code, 302)
                        self.assertIn('/admin/login/', response.url)
        self.meta.refresh_from_db()
        self.assertTrue(self.meta.is_superuser)

    def test_admin_permission_rechecks_database_for_stale_actor(self):
        request = RequestFactory().get('/admin/')
        request.user = self.meta
        self.assertTrue(admin.site.has_permission(request))
        for field in ['is_active', 'is_staff', 'is_superuser']:
            with self.subTest(field=field):
                get_user_model().objects.filter(pk=self.meta.pk).update(**{field: False})
                self.assertFalse(admin.site.has_permission(request))
                get_user_model().objects.filter(pk=self.meta.pk).update(**{field: True})
        request.user = AnonymousUser()
        self.assertFalse(admin.site.has_permission(request))

    def test_admin_login_requires_active_staff_superuser_even_with_all_permissions(self):
        for user in [self.member, self.commissioner, self.staff, self.inactive, self.nonstaff_super]:
            with self.subTest(user=user.username):
                response = self.client.post(reverse('admin:login'), self.credentials(user.username))
                self.assertEqual(response.status_code, 200)
                self.assertNotIn(SESSION_KEY, self.client.session)

    def test_admin_and_public_login_share_normalized_account_limit_across_addresses(self):
        for number in range(10):
            route = 'admin:login' if number % 2 else 'competition:login'
            response = self.client.post(reverse(route), self.credentials(password='wrong'),
                                        REMOTE_ADDR=f'192.0.2.{number + 1}')
            self.assertEqual(response.status_code, 200)
        for route in ['admin:login', 'competition:login']:
            for username in ['meta', ' meta ', '\uff4d\uff45\uff54\uff41', 'META']:
                with self.subTest(route=route, username=username):
                    response = self.client.post(reverse(route), self.credentials(username),
                                                REMOTE_ADDR='192.0.2.200')
                    self.assertEqual(response.status_code, 429)
                    self.assertEqual(response['Retry-After'], '900')
                    self.assertNotIn(SESSION_KEY, self.client.session)

    def test_admin_shares_address_limit_when_attacker_changes_username(self):
        for number in range(100):
            self.assertTrue(reserve_attempt(f'unknown-{number}', '192.0.2.77'))
        count = LoginThrottle.objects.count()
        response = self.client.post(reverse('admin:login'), self.credentials(), REMOTE_ADDR='192.0.2.77')
        self.assertEqual(response.status_code, 429)
        self.assertEqual(LoginThrottle.objects.count(), count)

    def test_admin_counts_missing_and_malformed_login_inputs(self):
        for number in range(10):
            response = self.client.post(reverse('admin:login'), {'password': '\x00'},
                                        REMOTE_ADDR=f'192.0.2.{number + 1}')
            self.assertEqual(response.status_code, 200)
        response = self.client.post(reverse('admin:login'), {}, REMOTE_ADDR='192.0.2.200')
        self.assertEqual(response.status_code, 429)

    def test_admin_success_rotates_session_clears_account_counter_and_retains_ip_counter(self):
        for _ in range(9):
            reserve_attempt('meta', '127.0.0.1')
        session = self.client.session
        session['prior'] = True
        session.save()
        old_key = session.session_key
        response = self.client.post(reverse('admin:login'), self.credentials(next=reverse('admin:index')))
        self.assertRedirects(response, reverse('admin:index'))
        self.assertEqual(self.client.session[SESSION_KEY], str(self.meta.pk))
        self.assertNotEqual(self.client.session.session_key, old_key)
        self.assertFalse(LoginThrottle.objects.filter(key=_key('account', account_name('meta'))).exists())
        self.assertEqual(LoginThrottle.objects.get(key=_key('address', '127.0.0.1')).failures, 10)

    def test_admin_login_rejects_external_next_and_csrf_failure_does_not_count_attempt(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post(reverse('admin:login'), self.credentials())
        self.assertEqual(response.status_code, 403)
        self.assertFalse(LoginThrottle.objects.exists())
        response = client.get(reverse('admin:login'))
        self.assertIn('no-store', response['Cache-Control'])
        response = client.post(reverse('admin:login'), self.credentials(next='https://evil.example/'),
                               HTTP_X_CSRFTOKEN=client.cookies['csrftoken'].value)
        self.assertEqual(response.status_code, 302)
        self.assertNotIn('evil.example', response.url)

    def test_registration_bounds_malformed_posts_before_form_and_password_work(self):
        route = reverse('competition:register')
        cases = [{}, {'username': 'x' * 5000}, {'username': '\x00'},
                 {'username': 'bad name', 'password1': 'x', 'password2': 'y'}]
        for number in range(20):
            self.assertEqual(self.client.post(route, cases[number % len(cases)]).status_code, 200)
        with patch('competition.forms.RegisterForm', side_effect=AssertionError('Form must not run')):
            response = self.client.post(route, {'username': 'new-name'})
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response['Retry-After'], '900')
        self.assertIn('no-store', response['Cache-Control'])
        self.assertFalse(get_user_model().objects.filter(username='new-name').exists())

    def test_registration_throttle_expires_and_does_not_block_login(self):
        for _ in range(20):
            self.assertTrue(reserve_registration('127.0.0.1'))
        self.assertFalse(reserve_registration('127.0.0.1'))
        response = self.client.post(reverse('competition:login'), self.credentials('member'))
        self.assertEqual(response.status_code, 302)
        self.client.logout()
        LoginThrottle.objects.update(window_started=timezone.now() - datetime.timedelta(minutes=16))
        self.assertTrue(reserve_registration('127.0.0.1'))

    def test_registration_get_is_uncached_put_is_rejected_and_csrf_is_required(self):
        route = reverse('competition:register')
        self.assertIn('no-store', self.client.get(route)['Cache-Control'])
        self.assertEqual(self.client.put(route).status_code, 405)
        self.assertEqual(Client(enforce_csrf_checks=True).post(route, {}).status_code, 403)
        self.assertFalse(LoginThrottle.objects.exists())

    def test_registration_rotates_session_and_cannot_assign_privileges(self):
        session = self.client.session
        session['prior'] = True
        session.save()
        old_key = session.session_key
        response = self.client.post(reverse('competition:register'), {
            'username': 'self-created', 'password1': self.password, 'password2': self.password,
            'is_staff': '1', 'is_superuser': '1', 'next': '//evil.example/',
        })
        self.assertRedirects(response, reverse('competition:leagues'))
        user = get_user_model().objects.get(username='self-created')
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertNotEqual(self.client.session.session_key, old_key)

    def test_anonymous_member_routes_do_not_disclose_private_league_existence(self):
        for name in ['overview', 'players', 'draft', 'standings', 'activity', 'settings']:
            for league_id in [self.league.pk, self.league.pk + 9999]:
                route = reverse(f'competition:{name}', args=[league_id])
                with self.subTest(route=route):
                    response = self.client.get(route)
                    self.assertEqual(response.status_code, 302)
                    self.assertTrue(response.url.startswith(reverse('competition:login') + '?next='))
