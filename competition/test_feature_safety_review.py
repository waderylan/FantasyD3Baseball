"""Independent adversarial coverage across league feature transactions."""
import datetime
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from league.models import Conference, ConferenceMembership, Player, RealTeam
from . import draft_clock, notifications, operations, services, trade_block, waivers
from .community_models import Notification, TradeListing
from .models import Draft, DraftClock, DraftPick, League, LeaguePolicy, RosterEntry, Team
from .operations_models import default_features
from .waiver_models import WaiverAccount, WaiverClaim
from . import tests as core_tests


class FeatureSafetyReviewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.owner = users.objects.create_user(username='safety-owner')
        cls.friend = users.objects.create_user(username='safety-friend')
        cls.replacement = users.objects.create_user(username='safety-replacement')
        conf = Conference.objects.create(name='Review conference', slug='safety-review')
        school = RealTeam.objects.create(name='Review school', abbreviation='SAFETY', conference=conf)
        ConferenceMembership.objects.create(team=school, conference=conf, season=2026, sport='baseball')
        cls.players = [Player.objects.create(first_name='Player', last_name=str(i), position='IF', season=2026, real_team=school) for i in range(8)]
        cls.league = services.create_league(actor=cls.owner, name='Review league', season=2026,
            conference_ids=[conf.pk], team_name='Home', roster_size=2)
        cls.home = cls.league.teams.get()
        cls.away = Team.objects.create(league=cls.league, owner=cls.friend, name='Away')
        cls.policy = LeaguePolicy.objects.create(league=cls.league,
            features={**default_features(), 'waivers': True, 'draft_clock': True})

    def active(self):
        League.objects.filter(pk=self.league.pk).update(status='active')
        self.league.refresh_from_db()

    def open(self, **options):
        return waivers.open_round(self.league, actor=self.owner,
            closes_at=timezone.now() + datetime.timedelta(hours=1), **options)

    def process(self, round, actor=None):
        with patch('competition.waivers.timezone.now', return_value=round.closes_at + datetime.timedelta(seconds=1)):
            return waivers.process_round(round, actor=actor or self.owner)

    def test_inactive_claim_owner_cannot_acquire_or_spend_budget(self):
        self.active()
        round = self.open(mode='faab', initial_budget=20)
        claim = waivers.submit_claim(self.away, self.players[0], actor=self.friend, bid=15)
        get_user_model().objects.filter(pk=self.friend.pk).update(is_active=False)
        self.assertEqual(self.process(round)['failed'], 1)
        claim.refresh_from_db()
        self.assertIn('inactive', claim.reason)
        self.assertEqual(WaiverAccount.objects.get(team=self.away).remaining, 20)
        self.assertFalse(RosterEntry.objects.exists())

    def test_old_manager_stale_objects_cannot_edit_claim_or_trade_block(self):
        self.active()
        services.add_player(self.away, self.players[0], actor=self.friend)
        round = self.open(mode='faab')
        claim = waivers.submit_claim(self.away, self.players[1], actor=self.friend, bid=3)
        Team.objects.filter(pk=self.away.pk).update(owner=self.replacement)
        for change in (
            lambda: waivers.change_claim(claim, actor=self.friend, action='cancel'),
            lambda: trade_block.list_player(self.away, self.players[0], actor=self.friend),
            lambda: trade_block.update_needs(self.away, actor=self.friend, positions=['P']),
        ):
            with self.assertRaises(PermissionDenied):
                change()
        self.process(round)
        claim.refresh_from_db()
        self.assertEqual(claim.status, 'failed')
        self.assertEqual(WaiverAccount.objects.get(team=self.away).remaining, 100)

    def test_late_full_roster_failure_keeps_budget_priority_and_current_players(self):
        self.active()
        round = self.open(mode='faab', initial_budget=10)
        claim = waivers.submit_claim(self.away, self.players[0], actor=self.friend, bid=8)
        for player in self.players[1:3]:
            services._acquire(self.away, player)
        self.process(round)
        claim.refresh_from_db()
        account = WaiverAccount.objects.get(team=self.away)
        self.assertEqual((claim.status, account.remaining, account.priority), ('failed', 10, 2))
        self.assertEqual(set(self.away.roster.filter(released_at__isnull=True).values_list('player_id', flat=True)),
            {self.players[1].pk, self.players[2].pk})

    def test_failed_optional_drop_restores_listing_inside_claim_savepoint(self):
        self.active()
        entry = services.add_player(self.away, self.players[0], actor=self.friend)
        listing = trade_block.list_player(self.away, self.players[0], actor=self.friend)
        round = self.open(mode='faab')
        waivers.submit_claim(self.away, self.players[1], actor=self.friend, bid=9, drop_player=self.players[0])
        with patch('competition.waivers.services._acquire', side_effect=ValidationError('Position no longer fits.')):
            self.process(round)
        entry.refresh_from_db()
        listing.refresh_from_db()
        self.assertIsNone(entry.released_at)
        self.assertTrue(listing.active)
        self.assertEqual(WaiverAccount.objects.get(team=self.away).remaining, 100)

    def test_equal_faab_bids_use_priority_then_ordered_team_rank(self):
        self.active()
        round = self.open(mode='faab', initial_budget=10)
        first = waivers.submit_claim(self.home, self.players[0], actor=self.owner, bid=10)
        preferred = waivers.submit_claim(self.home, self.players[1], actor=self.owner, bid=10)
        waivers.change_claim(preferred, actor=self.owner, action='up')
        other = waivers.submit_claim(self.away, self.players[1], actor=self.friend, bid=10)
        self.process(round)
        for claim in (first, preferred, other):
            claim.refresh_from_db()
        self.assertEqual((preferred.status, first.status, other.status), ('succeeded', 'failed', 'failed'))
        self.assertEqual(WaiverAccount.objects.get(team=self.home).remaining, 0)
        self.assertEqual(WaiverAccount.objects.get(team=self.away).remaining, 10)

    def test_commissioner_transfer_revokes_old_processor_permission(self):
        self.active()
        round = self.open()
        operations.transfer_commissioner(self.league, self.friend, actor=self.owner, reason='New commissioner')
        with self.assertRaises(PermissionDenied):
            self.process(round, actor=self.owner)
        self.assertEqual(self.process(round, actor=self.friend)['succeeded'], 0)

    def test_disabling_waivers_cancels_claims_and_unblocks_free_adds(self):
        self.active()
        round = self.open(mode='faab')
        claim = waivers.submit_claim(self.away, self.players[0], actor=self.friend, bid=10)
        operations.update_policy(self.league, actor=self.owner, roster_locked=False,
            features={**default_features(), 'waivers': False}, reason='Use free agents')
        claim.refresh_from_db()
        round.refresh_from_db()
        self.assertEqual(claim.status, 'cancelled')
        self.assertIsNotNone(round.processed_at)
        services.add_player(self.away, self.players[1], actor=self.friend)
        self.assertEqual(WaiverAccount.objects.get(team=self.away).remaining, 100)

    def test_outer_rollback_restores_awards_budget_claims_and_listing(self):
        self.active()
        entry = services.add_player(self.away, self.players[0], actor=self.friend)
        listing = trade_block.list_player(self.away, self.players[0], actor=self.friend)
        round = self.open(mode='faab')
        claim = waivers.submit_claim(self.away, self.players[1], actor=self.friend, bid=5, drop_player=self.players[0])
        with self.assertRaises(RuntimeError), transaction.atomic():
            self.process(round)
            raise RuntimeError('Outer operation failed')
        claim.refresh_from_db()
        round.refresh_from_db()
        entry.refresh_from_db()
        listing.refresh_from_db()
        self.assertEqual(claim.status, 'pending')
        self.assertIsNone(round.processed_at)
        self.assertIsNone(entry.released_at)
        self.assertTrue(listing.active)
        self.assertEqual(WaiverAccount.objects.get(team=self.away).remaining, 100)

    def test_clock_pick_next_turn_notification_and_rollback_are_atomic(self):
        draft_clock.configure_clock(self.league, actor=self.owner, timeout_seconds=60)
        services.start_draft(self.league, actor=self.owner, rounds=2)
        Notification.objects.all().delete()
        deadline = timezone.now() - datetime.timedelta(seconds=1)
        DraftClock.objects.filter(league=self.league).update(deadline=deadline)
        with patch('competition.draft_clock.SiteAudit.objects.create', side_effect=RuntimeError('Audit unavailable')):
            with self.assertRaises(RuntimeError):
                draft_clock.tick_draft(self.league.pk, expected_pick=1, expected_deadline=deadline)
        self.assertFalse(Notification.objects.exists())
        self.assertFalse(DraftPick.objects.exists())
        pick = draft_clock.tick_draft(self.league.pk, expected_pick=1, expected_deadline=deadline)
        self.assertEqual(pick.number, 1)
        self.assertEqual(list(Notification.objects.values_list('recipient_id', flat=True)), [self.friend.pk])

    def test_inactive_and_replaced_managers_do_not_receive_new_notifications(self):
        Team.objects.filter(pk=self.away.pk).update(owner=self.replacement)
        for recipient in (self.friend, self.replacement):
            if recipient == self.replacement:
                get_user_model().objects.filter(pk=recipient.pk).update(is_active=False)
            self.assertIsNone(notifications.emit(self.league, recipient.pk, 'trade', 'review:test',
                'Trade update', 'Details', '/leagues/'))
        self.assertFalse(Notification.objects.exists())


class WaiverProcessingConcurrencyReviewTests(TransactionTestCase):
    race = core_tests.SQLiteConcurrencyTests.race

    def setUp(self):
        core_tests.SQLiteConcurrencyTests.setUp(self)
        League.objects.filter(pk=self.league.pk).update(status='active')
        self.league.refresh_from_db()
        LeaguePolicy.objects.create(league=self.league, features={**default_features(), 'waivers': True})
        self.round = waivers.open_round(self.league, actor=self.owner,
            closes_at=timezone.now() + datetime.timedelta(hours=1), mode='faab', initial_budget=10)
        waivers.submit_claim(self.home, self.players[0], actor=self.owner, bid=7)
        waivers.submit_claim(self.away, self.players[0], actor=self.friend, bid=8)
        self.round.closes_at = timezone.now() - datetime.timedelta(seconds=1)
        self.round.save(update_fields=['closes_at'])

    def process(self):
        if waivers.process_round(self.round, actor=self.owner)['already_processed']:
            raise ValidationError('Already processed')

    def test_two_processors_award_and_charge_once(self):
        def verify(db):
            self.assertEqual(db.execute("SELECT COUNT(*) FROM competition_waiverclaim WHERE status='succeeded'").fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT SUM(remaining) FROM competition_waiveraccount').fetchone()[0], 12)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM competition_rosterentry WHERE released_at IS NULL').fetchone()[0], 1)
        self.race([self.process, self.process], verify)
