"""Independent HTTP checks for public league admission boundaries."""
import datetime

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from league.models import Conference
from . import services
from .models import Draft, League, LeaguePolicy, Week


class PublicAdmissionReviewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.owner = users.objects.create_user(username='review-owner')
        cls.joiner = users.objects.create_user(username='review-joiner')
        cls.conference = Conference.objects.create(name='Review conference', slug='admission-review')
        cls.league = services.create_league(actor=cls.owner, name='Public review league', season=2026,
            conference_ids=[cls.conference.pk], team_name='Host', visibility='public', max_teams=2)
        cls.join_url = reverse('competition:public_join', args=[cls.league.pk])
        cls.directory = reverse('competition:public_leagues')

    def test_sample_catalog_without_demo_policy_is_not_exposed_by_direct_route(self):
        self.conference.is_sample = True
        self.conference.save(update_fields=['is_sample'])
        self.client.force_login(self.joiner)
        for method in (self.client.get, self.client.post):
            self.assertEqual(method(self.join_url, {'team_name': 'Forbidden'}).status_code, 404)
        self.assertNotContains(self.client.get(self.directory), self.league.name)
        self.assertEqual(self.league.teams.count(), 1)

    def test_demo_policy_is_not_exposed_or_joined_even_if_visibility_is_public(self):
        LeaguePolicy.objects.create(league=self.league, is_demo=True)
        self.client.force_login(self.joiner)
        self.assertEqual(self.client.get(self.join_url).status_code, 404)
        self.assertEqual(self.client.post(self.join_url, {'team_name': 'Forbidden'}).status_code, 403)
        self.assertEqual(self.league.teams.count(), 1)

    def test_safe_methods_and_unsupported_writes_never_admit_a_team(self):
        self.client.force_login(self.joiner)
        for method in (self.client.get, self.client.head):
            self.assertEqual(method(self.join_url, {'team_name': 'GET cannot join'}).status_code, 200)
        for method in (self.client.put, self.client.patch, self.client.delete):
            self.assertEqual(method(self.join_url, {'team_name': 'Forbidden'}).status_code, 405)
        self.assertEqual(self.client.post(self.directory).status_code, 405)
        self.assertEqual(self.league.teams.count(), 1)

    def test_public_join_and_visibility_changes_require_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.joiner)
        self.assertEqual(client.post(self.join_url, {'team_name': 'No token'}).status_code, 403)
        client.force_login(self.owner)
        response = client.post(reverse('competition:settings', args=[self.league.pk]),
            {'action': 'listing', 'visibility': 'private', 'max_teams': 3})
        self.assertEqual(response.status_code, 403)
        self.league.refresh_from_db()
        self.assertEqual(self.league.visibility, 'public')
        self.assertEqual(self.league.teams.count(), 1)

    def test_join_post_rechecks_changed_visibility(self):
        self.client.force_login(self.joiner)
        self.assertEqual(self.client.get(self.join_url).status_code, 200)
        League.objects.filter(pk=self.league.pk).update(visibility='private')
        self.assertEqual(self.client.post(self.join_url, {'team_name': 'Late'}).status_code, 404)
        self.assertEqual(self.league.teams.count(), 1)

    def test_closed_draft_and_schedule_reject_direct_post(self):
        self.client.force_login(self.joiner)
        draft = Draft.objects.create(league=self.league, status='pending')
        self.assertContains(self.client.post(self.join_url, {'team_name': 'Late'}), 'Joining is closed')
        draft.delete()
        Week.objects.create(league=self.league, number=1,
            start_date=datetime.date(2026, 3, 2), end_date=datetime.date(2026, 3, 8))
        self.assertContains(self.client.post(self.join_url, {'team_name': 'Late'}), 'Joining is closed')
        self.assertEqual(self.league.teams.count(), 1)

    def test_duplicate_team_name_and_empty_post_do_not_create_membership(self):
        self.client.force_login(self.joiner)
        self.assertContains(self.client.post(self.join_url, {'team_name': 'Host'}), 'already in use')
        self.assertContains(self.client.post(self.join_url, {}), 'This field is required')
        self.assertEqual(self.league.teams.count(), 1)

    def test_listing_text_and_search_are_html_escaped(self):
        League.objects.filter(pk=self.league.pk).update(name='<script>alert(1)</script>')
        response = self.client.get(self.directory, {'q': '<script>'})
        self.assertContains(response, '&lt;script&gt;alert(1)&lt;/script&gt;')
        self.assertNotContains(response, '<script>alert(1)</script>')

    def test_malformed_filters_return_successful_empty_pages(self):
        for params in ({'season': '9' * 5000}, {'season': '\u0662\u0660\u0662\u0666'},
                       {'sport': 'private'}, {'page': '9' * 5000}):
            response = self.client.get(self.directory, params)
            self.assertEqual(response.status_code, 200)
            self.assertNotContains(response, 'review-owner')
