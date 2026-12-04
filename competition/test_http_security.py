"""Independent HTTP regressions for tenant access and untrusted browser input."""

import datetime
from urllib.parse import parse_qs, urlencode, urlsplit

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from league.models import Conference, ConferenceMembership, Player, RealGame, RealTeam
from . import services
from .models import Activity, Matchup, Team, Week


class HttpSecurityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.owner = users.objects.create_user(username='owner', password='A-strong-private-893-password')
        cls.friend = users.objects.create_user(username='friend', password='A-strong-private-893-password')
        cls.outsider = users.objects.create_user(username='outsider', password='A-strong-private-893-password')
        cls.conference = Conference.objects.create(name='Public Conference', slug='public')
        cls.other_conference = Conference.objects.create(name='Other Conference', slug='other')
        cls.school = RealTeam.objects.create(name='Public School', abbreviation='PUB', conference=cls.conference)
        ConferenceMembership.objects.create(team=cls.school, conference=cls.conference, season=2026, sport='baseball')
        cls.other_school = RealTeam.objects.create(name='Other School', abbreviation='OTH', conference=cls.other_conference)
        ConferenceMembership.objects.create(team=cls.other_school, conference=cls.other_conference, season=2026, sport='baseball')
        cls.player = Player.objects.create(first_name='Visible', last_name='Player', position='IF', real_team=cls.school, season=2026)
        cls.other_player = Player.objects.create(first_name='Hidden', last_name='Player', position='IF', real_team=cls.other_school, season=2026)
        cls.league = services.create_league(actor=cls.owner, name='Friends League', season=2026,
                                             conference_ids=[cls.conference.pk], team_name='Owner Team')
        cls.private = services.create_league(actor=cls.outsider, name='Secret League Title', season=2026,
                                              conference_ids=[cls.other_conference.pk], team_name='Secret Team Name')
        cls.team = cls.league.teams.get(owner=cls.owner)
        cls.private_team = cls.private.teams.get(owner=cls.outsider)
        cls.friend_team = Team.objects.create(league=cls.league, owner=cls.friend, name='Friend Team')
        cls.invitation = services.create_invitation(cls.league, actor=cls.owner, max_uses=3)
        cls.week = Week.objects.create(league=cls.league, number=1, start_date=datetime.date(2026, 3, 2), end_date=datetime.date(2026, 3, 8))
        cls.other_week = Week.objects.create(league=cls.private, number=1, start_date=datetime.date(2026, 3, 2), end_date=datetime.date(2026, 3, 8))
        cls.matchup = Matchup.objects.create(week=cls.week, home=cls.team, away=cls.friend_team)
        cls.other_matchup = Matchup.objects.create(week=cls.other_week, home=cls.private_team)
        Activity.objects.create(league=cls.private, team=cls.private_team, kind='test', description='SECRET-ACTIVITY-9381')

    def url(self, name, **kwargs):
        return reverse(f'competition:{name}', kwargs={'league_id': self.league.pk, **kwargs})

    def test_anonymous_reads_require_login_with_safe_return_path(self):
        response = self.client.get(self.url('players'))
        self.assertEqual(response.status_code, 302)
        parsed = urlsplit(response.url)
        self.assertEqual(parsed.path, '/login/')
        self.assertEqual(parse_qs(parsed.query)['next'], [self.url('players')])

    def test_other_league_not_listed_or_readable(self):
        self.client.force_login(self.owner)
        response = self.client.get(reverse('competition:leagues'))
        self.assertContains(response, 'Friends League')
        self.assertNotContains(response, 'Secret League Title')
        for page in ('overview', 'players', 'draft', 'schedule', 'standings', 'games', 'activity', 'settings', 'trades', 'disputes'):
            path = reverse(f'competition:{page}', kwargs={'league_id': self.private.pk})
            with self.subTest(page=page):
                self.assertEqual(self.client.get(path).status_code, 404)

    def test_cross_league_object_ids_are_rejected(self):
        self.client.force_login(self.owner)
        for path in (self.url('roster', team_id=self.private_team.pk),
                     self.url('player_detail', player_id=self.other_player.pk),
                     self.url('matchup', matchup_id=self.other_matchup.pk)):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)

    def test_catalog_player_ownership_is_only_current_league(self):
        self.client.force_login(self.owner)
        response = self.client.get(self.url('players'))
        self.assertContains(response, 'Visible')
        self.assertNotContains(response, 'Hidden')
        self.assertNotContains(response, 'Secret Team Name')
        response = self.client.get(self.url('activity'))
        self.assertNotContains(response, 'SECRET-ACTIVITY-9381')

    def test_member_cannot_read_or_change_commissioner_settings(self):
        self.client.force_login(self.friend)
        self.assertEqual(self.client.get(self.url('settings')).status_code, 403)
        response = self.client.post(self.url('settings'), {'action': 'invite', 'max_uses': '10', 'days': '7'})
        self.assertEqual(response.status_code, 403)
        response = self.client.post(self.url('revoke_invitation', invitation_id=self.invitation.pk))
        self.assertEqual(response.status_code, 403)
        self.invitation.refresh_from_db()
        self.assertTrue(self.invitation.is_valid)

    def test_mutations_reject_get_and_require_csrf(self):
        paths = [self.url('player_action', player_id=self.player.pk, action='add'),
                 self.url('draft_action', action='start'),
                 self.url('revoke_invitation', invitation_id=self.invitation.pk)]
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.owner)
        for path in paths:
            with self.subTest(path=path):
                self.assertEqual(client.get(path).status_code, 405)
                self.assertEqual(client.post(path).status_code, 403)

    def test_school_filter_rejects_malformed_unicode_or_very_large_ids_without_500(self):
        self.client.force_login(self.owner)
        for value in ('abc', '²', '9' * 5000, '-1', '1 OR 1=1'):
            with self.subTest(value=value[:20]):
                response = self.client.get(self.url('players'), {'school': value})
                self.assertIn(response.status_code, (200, 400, 404))

    def test_bad_pagination_and_search_remain_bounded(self):
        self.client.force_login(self.owner)
        for value in ('abc', '-1', '99999999999999999999999999', '9' * 5000):
            with self.subTest(value=value[:20]):
                response = self.client.get(self.url('players'), {'page': value, 'q': 'Visible'})
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, 'Secret League Title')

    def test_malformed_post_ids_return_client_errors(self):
        self.client.force_login(self.owner)
        cases = [(self.url('draft_action', action='pick'), {'player_id': 'abc', 'expected_pick': '1'}),
                 (self.url('settings'), {'action': 'freeze', 'week_id': 'abc'}),
                 (self.url('disputes'), {'action': 'approve', 'dispute_id': 'abc'})]
        for path, data in cases:
            with self.subTest(path=path):
                self.assertIn(self.client.post(path, data).status_code, (302, 400, 404))

    def test_invitation_login_link_retains_invite_destination(self):
        join = reverse('competition:join', args=[self.invitation.token])
        response = self.client.get(join)
        self.assertEqual(parse_qs(urlsplit(response.url).query).get('next'), [join])
        login_page = self.client.get(response.url)
        self.assertContains(login_page, 'register')
        self.assertContains(login_page, 'next=')

    def test_registration_returns_to_invitation(self):
        join = reverse('competition:join', args=[self.invitation.token])
        response = self.client.post(reverse('competition:register') + '?' + urlencode({'next': join}),
                                    {'username': 'newinvitee', 'password1': 'InviteePrivate-4389-pass',
                                     'password2': 'InviteePrivate-4389-pass', 'next': join})
        self.assertRedirects(response, join, fetch_redirect_response=False)

    def test_registration_ignores_external_redirect(self):
        response = self.client.post(reverse('competition:register'),
                                    {'username': 'newaccount', 'password1': 'InviteePrivate-4389-pass',
                                     'password2': 'InviteePrivate-4389-pass', 'next': 'https://evil.example/'})
        self.assertRedirects(response, reverse('competition:leagues'), fetch_redirect_response=False)

    def test_login_does_not_allow_external_redirect(self):
        response = self.client.post(reverse('competition:login'), {'username': 'owner',
                                    'password': 'A-strong-private-893-password', 'next': 'https://evil.example/'})
        self.assertEqual(response.status_code, 302)
        self.assertNotIn('evil.example', response.url)

    def test_login_rotates_session_and_logout_requires_post(self):
        session = self.client.session
        session['untrusted_marker'] = True
        session.save()
        old_key = session.session_key
        response = self.client.post(reverse('competition:login'), {'username': 'owner', 'password': 'A-strong-private-893-password'})
        self.assertEqual(response.status_code, 302)
        self.assertNotEqual(self.client.session.session_key, old_key)
        self.assertEqual(self.client.get(reverse('competition:logout')).status_code, 405)

    def test_failed_login_throttle_blocks_account_across_addresses(self):
        path = reverse('competition:login')
        for number in range(10):
            response = self.client.post(path, {'username': 'owner', 'password': 'wrong'}, REMOTE_ADDR=f'192.0.2.{number + 1}')
            self.assertEqual(response.status_code, 200)
        response = self.client.post(path, {'username': 'owner', 'password': 'wrong'}, REMOTE_ADDR='192.0.2.200')
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response['Retry-After'], '900')

    def test_login_throttle_normalizes_padding_and_unicode_like_auth_form(self):
        path = reverse('competition:login')
        for number in range(10):
            response = self.client.post(path, {'username': 'owner', 'password': 'wrong'}, REMOTE_ADDR=f'192.0.2.{number + 1}')
            self.assertEqual(response.status_code, 200)
        for username in (' owner ', 'ｏｗｎｅｒ'):
            with self.subTest(username=username):
                response = self.client.post(path, {'username': username, 'password': 'wrong'}, REMOTE_ADDR='192.0.2.200')
                self.assertEqual(response.status_code, 429)

    def test_successful_login_resets_account_attempts(self):
        path = reverse('competition:login')
        for _ in range(9):
            self.assertEqual(self.client.post(path, {'username': 'owner', 'password': 'wrong'}).status_code, 200)
        self.assertEqual(self.client.post(path, {'username': 'owner', 'password': 'A-strong-private-893-password'}).status_code, 302)
        self.client.logout()
        for _ in range(10):
            self.assertEqual(self.client.post(path, {'username': 'owner', 'password': 'wrong'}).status_code, 200)

    def test_blocked_address_cannot_create_unbounded_throttle_rows(self):
        from .auth import reserve_attempt
        from .models import LoginThrottle
        for number in range(100):
            self.assertTrue(reserve_attempt(f'newname{number}', '192.0.2.123'))
        count = LoginThrottle.objects.count()
        for number in range(100, 105):
            self.assertFalse(reserve_attempt(f'newname{number}', '192.0.2.123'))
        self.assertEqual(LoginThrottle.objects.count(), count)

    def test_throttle_expiry_allows_new_attempt(self):
        from django.utils import timezone
        from .auth import reserve_attempt
        from .models import LoginThrottle
        for _ in range(10):
            self.assertTrue(reserve_attempt('owner', '192.0.2.123'))
        self.assertFalse(reserve_attempt('owner', '192.0.2.123'))
        LoginThrottle.objects.update(window_started=timezone.now() - datetime.timedelta(minutes=16))
        self.assertTrue(reserve_attempt('owner', '192.0.2.123'))

    def test_unscoped_team_and_legacy_demo_routes_are_unreachable(self):
        self.client.force_login(self.owner)
        for path in ('/demo/start/', '/demo/team/1/', '/players/', '/commissioner/', '/settings/'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)
