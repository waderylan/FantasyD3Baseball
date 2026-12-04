"""HTTP input bounds and manager-replacement claim privacy."""
import datetime

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from league.models import Conference, ConferenceMembership, Player, RealTeam
from . import operations, services, waivers
from .models import League, LeaguePolicy, Team
from .operations_models import default_features


class WaiverInputReviewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.owner = users.objects.create_user(username='waiver-ui-owner')
        cls.old = users.objects.create_user(username='waiver-ui-old')
        cls.new = users.objects.create_user(username='waiver-ui-new')
        conference = Conference.objects.create(name='Waiver UI source', slug='waiver-ui-review')
        school = RealTeam.objects.create(name='Waiver UI college', abbreviation='WUI', conference=conference)
        ConferenceMembership.objects.create(team=school, conference=conference, season=2026, sport='baseball')
        cls.player = Player.objects.create(first_name='Secret', last_name='Target', position='P', season=2026, real_team=school)
        cls.league = services.create_league(actor=cls.owner, name='Waiver review', season=2026,
            conference_ids=[conference.pk], team_name='Owner')
        League.objects.filter(pk=cls.league.pk).update(status='active')
        cls.league.refresh_from_db()
        cls.team = Team.objects.create(league=cls.league, owner=cls.old, name='Away')
        LeaguePolicy.objects.create(league=cls.league, features={**default_features(), 'waivers': True})
        cls.round = waivers.open_round(cls.league, actor=cls.owner,
            closes_at=timezone.now() + datetime.timedelta(hours=1), mode='faab')
        cls.claim = waivers.submit_claim(cls.team, cls.player, actor=cls.old, bid=73)
        cls.url = reverse('competition:waivers', args=[cls.league.pk])

    def test_malformed_player_query_is_rejected_before_integer_conversion(self):
        self.client.force_login(self.owner)
        for value in ('9' * 5000, '9' * 19, '-1', '\u0661', 'not-a-player'):
            with self.subTest(value=value[:20]):
                self.assertEqual(self.client.get(self.url, {'player': value}).status_code, 404)

    def test_replaced_manager_claim_and_bid_are_hidden_from_new_owner_and_commissioner(self):
        Team.objects.filter(pk=self.team.pk).update(owner=self.new)
        self.client.force_login(self.old)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        for actor in (self.new, self.owner):
            self.client.force_login(actor)
            response = self.client.get(self.url)
            self.assertNotContains(response, 'Secret Target')
            self.assertNotContains(response, '>73<')
            action = reverse('competition:waiver_claim_action', args=[self.league.pk, self.claim.pk, 'cancel'])
            self.assertEqual(self.client.post(action).status_code, 404)

    def test_replacement_manager_can_submit_same_target_without_inheriting_old_bid(self):
        operations.reassign_team(self.team, self.new, actor=self.owner, reason='Replace manager')
        self.claim.refresh_from_db()
        self.assertEqual(self.claim.status, 'cancelled')
        replacement = waivers.submit_claim(self.team, self.player, actor=self.new, bid=12)
        self.assertNotEqual(replacement.pk, self.claim.pk)
        self.assertEqual((self.claim.bid, replacement.bid), (73, 12))
        self.client.force_login(self.new)
        response = self.client.get(self.url)
        self.assertEqual([item.pk for item in response.context['page']], [replacement.pk])
        self.assertNotContains(response, '>73<')
