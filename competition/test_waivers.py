"""Private, race-serialized waiver awards and complete roster transactions."""
import datetime as dt
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.utils import timezone

from league.models import Conference, Player, RealTeam
from .models import League, LeaguePolicy, RosterEntry, Team
from .waiver_models import WaiverAccount, WaiverClaim
from .waivers import cancel_round, change_claim, open_round, process_round, submit_claim
from .services import add_player


class WaiverTests(TestCase):
    def setUp(self):
        self.first = get_user_model().objects.create_user('first')
        self.second = get_user_model().objects.create_user('second')
        self.stranger = get_user_model().objects.create_user('stranger')
        self.conference = Conference.objects.create(name='Test', slug='test')
        self.school = RealTeam.objects.create(name='College', abbreviation='COL', conference=self.conference)
        self.league = League.objects.create(name='League', commissioner=self.first, season=2026, status='active', roster_size=2)
        self.league.conferences.add(self.conference)
        self.policy = LeaguePolicy.objects.create(league=self.league, features={'waivers': True})
        self.a = Team.objects.create(league=self.league, owner=self.first, name='A')
        self.b = Team.objects.create(league=self.league, owner=self.second, name='B')
        self.players = [Player.objects.create(real_team=self.school, first_name='Player', last_name=str(i), position='IF', season=2026) for i in range(8)]
        self.now = timezone.now()
        self.deadline = self.now + dt.timedelta(hours=1)

    def open(self, **options):
        return open_round(self.league, actor=self.first, closes_at=self.deadline, **options)

    def process(self, round):
        with patch('competition.waivers.timezone.now', return_value=self.deadline + dt.timedelta(seconds=1)):
            return process_round(round, actor=self.first)

    def test_rolling_award_moves_winner_last_and_ranked_fallback_is_private(self):
        round = self.open()
        a1 = submit_claim(self.a, self.players[0], actor=self.first)
        a2 = submit_claim(self.a, self.players[1], actor=self.first)
        b1 = submit_claim(self.b, self.players[0], actor=self.second)
        b2 = submit_claim(self.b, self.players[1], actor=self.second)
        result = self.process(round)
        self.assertEqual((result['succeeded'], result['failed']), (2, 2))
        self.assertTrue(self.a.roster.filter(player=self.players[0], released_at__isnull=True).exists())
        self.assertTrue(self.b.roster.filter(player=self.players[1], released_at__isnull=True).exists())
        self.assertEqual(list(WaiverAccount.objects.order_by('priority').values_list('team_id', flat=True)), [self.a.pk, self.b.pk])
        self.assertTrue(self.process(round)['already_processed'])
        self.assertEqual(RosterEntry.objects.count(), 2)
        self.assertFalse(self.league.activity.filter(description__contains='bid').exists())

    def test_faab_high_bid_budget_depletion_tie_break_and_no_negative_balance(self):
        round = self.open(mode='faab', initial_budget=10)
        a1 = submit_claim(self.a, self.players[0], actor=self.first, bid=7)
        b1 = submit_claim(self.b, self.players[0], actor=self.second, bid=9)
        b2 = submit_claim(self.b, self.players[1], actor=self.second, bid=9)
        a2 = submit_claim(self.a, self.players[2], actor=self.first, bid=3)
        self.process(round)
        for claim in (a1, b1, b2, a2):
            claim.refresh_from_db()
        self.assertEqual([x.status for x in (a1, b1, b2, a2)], ['failed', 'succeeded', 'failed', 'succeeded'])
        self.assertEqual(self.a.waiver_account.remaining, 7)
        self.assertEqual(self.b.waiver_account.remaining, 1)
        self.assertIn('budget', b2.reason)

    def test_optional_drop_is_atomic_when_acquisition_fails_and_history_is_preserved(self):
        old = add_player(self.a, self.players[0], actor=self.first)
        round = self.open(mode='faab')
        claim = submit_claim(self.a, self.players[1], actor=self.first, drop_player=self.players[0], bid=5)
        with patch('competition.waivers.services._acquire', side_effect=ValidationError('No slot.')):
            self.process(round)
        old.refresh_from_db()
        claim.refresh_from_db()
        self.assertIsNone(old.released_at)
        self.assertEqual(claim.status, 'failed')
        self.assertEqual(self.a.waiver_account.remaining, 100)
        self.assertEqual(self.a.waiver_account.priority, 1)
        next_round = open_round(self.league, actor=self.first, closes_at=self.deadline + dt.timedelta(days=1), mode='faab')
        replacement = submit_claim(self.a, self.players[1], actor=self.first, drop_player=self.players[0], bid=5)
        with patch('competition.waivers.timezone.now', return_value=next_round.closes_at + dt.timedelta(seconds=1)):
            process_round(next_round, actor=self.first)
        old.refresh_from_db()
        self.assertIsNotNone(old.released_at)
        self.assertTrue(self.a.roster.filter(player=self.players[1], released_at__isnull=True).exists())

    def test_foreign_owner_league_universe_stale_owner_deadline_and_flags(self):
        round = self.open()
        with self.assertRaises(PermissionDenied):
            submit_claim(self.b, self.players[0], actor=self.first)
        foreign = Player.objects.create(real_team=self.school, first_name='Other', last_name='Year', position='IF', season=2027)
        with self.assertRaises(ValidationError):
            submit_claim(self.a, foreign, actor=self.first)
        claim = submit_claim(self.a, self.players[0], actor=self.first)
        Team.objects.filter(pk=self.a.pk).update(owner=self.stranger)
        self.process(round)
        claim.refresh_from_db()
        self.assertEqual(claim.status, 'failed')
        self.assertIn('ownership', claim.reason)
        self.assertEqual(self.a.waiver_account.priority, 1)
        self.policy.features = {'waivers': False}
        self.policy.save()
        with self.assertRaises(ValidationError):
            self.open()

    def test_closed_round_blocked_free_add_demo_cancel_and_stale_cancel(self):
        round = self.open()
        claim = submit_claim(self.a, self.players[0], actor=self.first)
        with self.assertRaises(ValidationError):
            add_player(self.a, self.players[1], actor=self.first)
        with self.assertRaises(ValidationError):
            process_round(round, actor=self.first)
        with patch('competition.waivers.timezone.now', return_value=self.deadline):
            with self.assertRaises(ValidationError):
                submit_claim(self.a, self.players[1], actor=self.first)
        cancel_round(round, actor=self.first)
        claim.refresh_from_db()
        self.assertEqual(claim.status, 'cancelled')
        new = self.open()
        cancel_round(round, actor=self.first)
        new.refresh_from_db()
        self.assertIsNone(new.processed_at)
        self.policy.is_demo = True
        self.policy.save()
        with self.assertRaises(PermissionDenied):
            submit_claim(self.a, self.players[1], actor=self.first)

    def test_claim_ranking_and_cancellation_enforce_owner_and_pending_deadline(self):
        self.open()
        one = submit_claim(self.a, self.players[0], actor=self.first)
        two = submit_claim(self.a, self.players[1], actor=self.first)
        with self.assertRaises(PermissionDenied):
            change_claim(one, actor=self.second, action='cancel')
        change_claim(two, actor=self.first, action='up')
        self.assertEqual(list(WaiverClaim.objects.order_by('rank').values_list('pk', flat=True)), [two.pk, one.pk])
        change_claim(one, actor=self.first, action='cancel')
        one.refresh_from_db()
        self.assertEqual(one.status, 'cancelled')
