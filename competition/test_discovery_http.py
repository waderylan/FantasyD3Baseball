"""Public signup exposes listings while member data stays behind league access."""
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from league.models import Conference
from . import services
from .models import Invitation, LeaguePolicy


class PublicLeagueHttpTests(TestCase):
    def setUp(self):
        users = get_user_model()
        self.owner = users.objects.create_user(username='listing-owner')
        self.friend = users.objects.create_user(username='listing-friend')
        self.conference = Conference.objects.create(name='Real conference', slug='listing-source')
        self.public = services.create_league(actor=self.owner, name='Open softball group', season=2026,
            sport='softball', conference_ids=[self.conference.pk], team_name='Owner', visibility='public', max_teams=2)
        self.private = services.create_league(actor=self.owner, name='PRIVATE NAME MUST STAY PRIVATE', season=2026,
            sport='baseball', conference_ids=[self.conference.pk], team_name='Owner')
        self.directory = reverse('competition:public_leagues')
        self.join_url = reverse('competition:public_join', args=[self.public.pk])

    def test_home_and_directory_list_open_leagues_without_private_details(self):
        for url in (reverse('competition:landing'), self.directory):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, self.public.name)
            self.assertNotContains(response, self.private.name)
            self.assertNotContains(response, self.owner.username)
        self.assertEqual(self.client.get(reverse('competition:overview', args=[self.public.pk])).status_code, 302)
        self.assertEqual(self.client.get(reverse('competition:public_join', args=[self.private.pk])).status_code, 404)

    def test_anonymous_join_preserves_signup_destination_and_never_creates_team(self):
        response = self.client.get(self.join_url)
        self.assertContains(response, 'Create account')
        link = BeautifulSoup(response.content, 'html.parser').find('a', string='Create account')
        self.assertEqual(parse_qs(urlsplit(link['href']).query)['next'], [self.join_url])
        response = self.client.post(self.join_url, {'team_name': 'Anonymous'})
        self.assertRedirects(response, reverse('competition:login') + '?next=' + self.join_url, fetch_redirect_response=False)
        self.assertEqual(self.public.teams.count(), 1)

    def test_member_join_fills_capacity_and_removes_home_listing(self):
        self.client.force_login(self.friend)
        response = self.client.post(self.join_url, {'team_name': 'Friend', 'owner_id': self.owner.pk})
        self.assertRedirects(response, reverse('competition:overview', args=[self.public.pk]))
        self.assertEqual(self.public.teams.get(name='Friend').owner_id, self.friend.pk)
        self.client.logout()
        self.assertNotContains(self.client.get(self.directory), self.public.name)
        self.assertContains(self.client.get(self.join_url), 'Joining is closed')

    def test_listing_changes_require_the_commissioner_and_take_effect_on_homepage(self):
        self.client.force_login(self.friend)
        self.assertEqual(self.client.post(reverse('competition:settings', args=[self.public.pk]),
            {'action': 'listing', 'visibility': 'private', 'max_teams': 3}).status_code, 404)
        services.public_join_league(self.public, actor=self.friend, team_name='Friend')
        self.assertEqual(self.client.post(reverse('competition:settings', args=[self.public.pk]),
            {'action': 'listing', 'visibility': 'private', 'max_teams': 3}).status_code, 403)
        self.client.force_login(self.owner)
        response = self.client.post(reverse('competition:settings', args=[self.public.pk]),
            {'action': 'listing', 'visibility': 'private', 'max_teams': 3})
        self.assertEqual(response.status_code, 302)
        self.public.refresh_from_db()
        self.assertEqual((self.public.visibility, self.public.max_teams), ('private', 3))
        self.client.logout()
        self.assertNotContains(self.client.get(self.directory), self.public.name)

    def test_shared_and_single_use_links_can_be_created_from_commissioner_page(self):
        self.client.force_login(self.owner)
        url = reverse('competition:settings', args=[self.private.pk])
        self.assertEqual(self.client.post(url, {'action': 'invite', 'days': 7, 'max_uses': ''}).status_code, 302)
        self.assertEqual(self.client.post(url, {'action': 'invite', 'days': 7, 'max_uses': 1}).status_code, 302)
        invitations = list(Invitation.objects.filter(league=self.private).order_by('pk'))
        self.assertEqual([item.max_uses for item in invitations], [None, 1])
        self.assertNotEqual(invitations[0].token, invitations[1].token)

    def test_archived_suspended_and_started_leagues_are_not_advertised(self):
        for field in ('archived_at', 'suspended_at'):
            from django.utils import timezone
            policy, _ = LeaguePolicy.objects.get_or_create(league=self.public)
            setattr(policy, field, timezone.now())
            policy.save()
            self.assertNotContains(self.client.get(self.directory), self.public.name)
            self.assertEqual(self.client.get(self.join_url).status_code, 404)
            setattr(policy, field, None)
            policy.save()
        self.public.status = 'active'
        self.public.save(update_fields=['status'])
        self.assertNotContains(self.client.get(self.directory), self.public.name)

    def test_directory_filters_and_pagination(self):
        self.assertContains(self.client.get(self.directory, {'sport': 'softball', 'q': 'Open'}), self.public.name)
        self.assertNotContains(self.client.get(self.directory, {'sport': 'baseball'}), self.public.name)
        self.assertNotContains(self.client.get(self.directory, {'season': '2027'}), self.public.name)
        for number in range(13):
            services.create_league(actor=self.owner, name=f'Public numbered {number}', season=2026,
                conference_ids=[self.conference.pk], team_name='Owner', visibility='public')
        response = self.client.get(self.directory, {'page': 2})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['page'].paginator.count, 14)
        self.assertEqual(len(response.context['page']), 2)
