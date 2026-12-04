"""Owned roster cleanup remains available after source eligibility changes."""
import datetime as dt
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from competition import scoring, services
from competition.models import League, Lineup, RosterEntry, Team, Week
from league.models import Conference, ConferenceMembership, HittingGameLog, Player, RealGame, RealTeam


class OwnedPlayerRouteTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(username='owned-player-owner')
        self.friend = get_user_model().objects.create_user(username='owned-player-friend')
        self.conference = Conference.objects.create(name='Annual conference', slug='owned-annual')
        self.school = RealTeam.objects.create(name='Annual school', abbreviation='OWNED', conference=self.conference)
        self.membership = ConferenceMembership.objects.create(team=self.school, conference=self.conference, season=2026, sport='baseball')
        self.player = Player.objects.create(real_team=self.school, first_name='Existing', last_name='Player', season=2026, position='IF')
        self.league = League.objects.create(name='Roster cleanup', commissioner=self.owner, season=2026, status='active')
        self.league.conferences.add(self.conference)
        self.home = Team.objects.create(league=self.league, owner=self.owner, name='Home')
        self.away = Team.objects.create(league=self.league, owner=self.friend, name='Away')
        self.entry = RosterEntry.objects.create(league=self.league, team=self.home, player=self.player, slot_type='IF', slot_number=1,
            acquired_at=dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc))
        self.week = Week.objects.create(league=self.league, number=1, start_date=dt.date(2026, 3, 2), end_date=dt.date(2026, 3, 8), locked_at=timezone.now())
        self.snapshot = Lineup.objects.create(team=self.home, week=self.week, player=self.player, slot_type='IF', slot_number=1, frozen=True)
        opponent = RealTeam.objects.create(name='Opponent', abbreviation='OPP')
        game = RealGame.objects.create(date=dt.date(2026, 3, 3), home_team=self.school, away_team=opponent)
        HittingGameLog.objects.create(player=self.player, game=game, ab=1, hits=1)
        self.client.force_login(self.owner)

    def url(self, action):
        return reverse('competition:player_action', args=[self.league.pk, self.player.pk, action])

    def assert_preserved_drop(self):
        self.assertEqual(self.client.post(self.url('drop')).status_code, 302)
        self.entry.refresh_from_db(); self.snapshot.refresh_from_db()
        self.assertIsNotNone(self.entry.released_at)
        self.assertEqual((self.entry.player_id, self.snapshot.player_id), (self.player.pk, self.player.pk))
        self.assertEqual(scoring.team_week_points(self.home, self.week), Decimal('1'))
        self.assertEqual(RosterEntry.objects.filter(player=self.player).count(), 1)

    def test_owner_can_drop_unknown_position_without_rewriting_historical_lineups(self):
        Player.objects.filter(pk=self.player.pk).update(position='UNK')
        self.assertFalse(services.eligible_players(self.league).exists())
        self.assert_preserved_drop()
        self.player.refresh_from_db(); self.assertEqual(self.player.position, 'UNK')

    def test_owner_can_drop_after_annual_membership_is_removed(self):
        self.membership.delete()
        self.assertFalse(services.eligible_players(self.league).exists())
        self.assert_preserved_drop()
        self.assertFalse(ConferenceMembership.objects.filter(team=self.school).exists())

    def test_add_still_requires_current_annual_pool_and_known_position(self):
        self.membership.delete()
        self.assertEqual(self.client.post(self.url('add')).status_code, 404)
        self.entry.refresh_from_db(); self.assertIsNone(self.entry.released_at)
        self.membership.pk = None; self.membership.save()
        Player.objects.filter(pk=self.player.pk).update(position='UNK')
        self.assertEqual(self.client.post(self.url('add')).status_code, 404)
        self.assertEqual(RosterEntry.objects.filter(player=self.player, released_at__isnull=True).count(), 1)

    def test_move_uses_owned_record_and_retains_position_validation(self):
        Player.objects.filter(pk=self.player.pk).update(position='UNK')
        response = self.client.post(self.url('move'), {'slot_type': 'BN', 'slot_number': '1'})
        self.assertEqual(response.status_code, 302)
        self.entry.refresh_from_db()
        self.assertEqual((self.entry.slot_type, self.entry.slot_number, self.entry.released_at), ('IF', 1, None))
        self.assertEqual(RosterEntry.objects.count(), 1)

    def test_foreign_team_targeting_and_another_managers_owned_player_are_denied(self):
        foreign_league = League.objects.create(name='Other league', commissioner=self.owner, season=2026, status='active')
        foreign = Team.objects.create(league=foreign_league, owner=self.owner, name='Foreign')
        for action in ('drop', 'move', 'add'):
            self.assertEqual(self.client.post(self.url(action), {'team_id': foreign.pk}).status_code, 403)
        self.client.force_login(self.friend)
        self.assertEqual(self.client.post(self.url('drop'), {'team_id': self.home.pk}).status_code, 403)
        self.assertEqual(self.client.post(self.url('drop')).status_code, 404)
        self.entry.refresh_from_db(); self.assertIsNone(self.entry.released_at)
