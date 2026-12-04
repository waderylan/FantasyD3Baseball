"""Private, race-serialized waiver awards and complete roster transactions."""
import datetime as dt
import io
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse
from django.utils import timezone

from league.models import Conference, ConferenceMembership, Player, RealTeam
from .models import League, LeaguePolicy, RosterEntry, Team
from .waiver_models import WaiverAccount, WaiverClaim
from .waivers import cancel_round, change_claim, open_round, process_round, process_due_round, submit_claim
from .services import add_player


class WaiverTests(TestCase):
    def setUp(self):
        self.first = get_user_model().objects.create_user('first')
        self.second = get_user_model().objects.create_user('second')
        self.stranger = get_user_model().objects.create_user('stranger')
        self.conference = Conference.objects.create(name='Test', slug='test')
        self.school = RealTeam.objects.create(name='College', abbreviation='COL', conference=self.conference)
        ConferenceMembership.objects.create(team=self.school, conference=self.conference, season=2026, sport='baseball')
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

    def test_faab_equal_bid_uses_priority_and_failed_claim_does_not_spend(self):
        round = self.open(mode='faab', initial_budget=10)
        first = submit_claim(self.a, self.players[0], actor=self.first, bid=5)
        second = submit_claim(self.b, self.players[0], actor=self.second, bid=5)
        self.process(round)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((first.status, second.status), ('succeeded', 'failed'))
        self.assertEqual((self.a.waiver_account.remaining, self.b.waiver_account.remaining), (5, 10))
        self.assertEqual((self.a.waiver_account.priority, self.b.waiver_account.priority), (2, 1))

    def test_private_claim_pages_actions_disabled_flag_and_csrf(self):
        round = self.open(mode='faab')
        claim = submit_claim(self.a, self.players[0], actor=self.first, bid=71)
        url = reverse('competition:waivers', args=[self.league.pk])
        self.client.force_login(self.second)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Player 0')
        self.assertNotContains(response, '>71<')
        action = reverse('competition:waiver_claim_action', args=[self.league.pk, claim.pk, 'cancel'])
        self.assertEqual(self.client.post(action).status_code, 404)
        self.client.force_login(self.stranger)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.first)
        self.assertContains(self.client.get(url), 'Player 0')
        players_url = reverse('competition:players', args=[self.league.pk])
        self.assertContains(self.client.get(players_url), '?player=')
        self.assertNotContains(self.client.get(players_url), '>Assign</button>')
        from django.test import Client
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.first)
        self.assertEqual(csrf_client.post(action).status_code, 403)
        self.assertEqual(self.client.get(action).status_code, 405)
        self.policy.features = {'waivers': False}
        self.policy.save()
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(action).status_code, 404)

    def test_owner_can_revise_bid_drop_and_reopen_cancelled_claim_before_deadline(self):
        round = self.open(mode='faab')
        claim = submit_claim(self.a, self.players[0], actor=self.first, bid=5)
        change_claim(claim, actor=self.first, action='cancel')
        revised = submit_claim(self.a, self.players[0], actor=self.first, bid=7)
        self.assertEqual((revised.pk, revised.bid, revised.status), (claim.pk, 7, 'pending'))
        self.assertEqual(round.claims.count(), 1)
        self.assertEqual(self.a.waiver_account.remaining, 100)

    def test_manual_command_authority_idempotence_and_expired_drop_recheck(self):
        entry = add_player(self.a, self.players[0], actor=self.first)
        round = self.open()
        claim = submit_claim(self.a, self.players[1], actor=self.first, drop_player=self.players[0])
        entry.released_at = timezone.now()
        entry.save()
        with patch('competition.waivers.timezone.now', return_value=self.deadline + dt.timedelta(seconds=1)):
            with self.assertRaises(CommandError):
                call_command('process_waivers', league=self.league.pk, actor='second', stdout=io.StringIO())
            call_command('process_waivers', league=self.league.pk, actor='first', stdout=io.StringIO())
            call_command('process_waivers', league=self.league.pk, actor='first', stdout=io.StringIO())
        claim.refresh_from_db()
        self.assertEqual(claim.status, 'failed')
        self.assertFalse(self.a.roster.filter(player=self.players[1]).exists())
        self.assertEqual(self.a.waiver_account.priority, 1)

    def test_local_deadline_form_converts_timezone_and_rejects_clock_gap(self):
        from .waiver_forms import WaiverDeadlineForm
        data = {'mode': 'rolling', 'initial_budget': 100, 'timezone_name': 'America/New_York', 'closes_at': '2026-12-06 20:00'}
        form = WaiverDeadlineForm(data)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['closes_at'].isoformat(), '2026-12-07T01:00:00+00:00')
        for clock in ('2026-03-08 02:30', '2026-11-01 01:30', 'not a date'):
            self.assertFalse(WaiverDeadlineForm({**data, 'closes_at': clock}).is_valid())
        self.assertTrue(WaiverDeadlineForm({**data, 'closes_at': '2026-11-01 01:30-05:00'}).is_valid())

    def test_system_due_round_has_no_impersonated_actor_and_is_idempotent(self):
        round = self.open(mode='faab')
        claim = submit_claim(self.b, self.players[0], actor=self.second, bid=5)
        self.assertTrue(process_due_round(round.pk, now=self.now)['not_due'])
        result = process_due_round(round.pk, now=self.deadline + dt.timedelta(seconds=1))
        self.assertEqual(result['succeeded'], 1)
        self.assertTrue(process_due_round(round.pk)['already_processed'])
        self.assertEqual(self.league.waiver_accounts.get(team=self.b).remaining, 95)
        self.assertIsNone(self.league.activity.get(kind='waiver_add').actor_id)
        from .models import SiteAudit
        self.assertIsNone(SiteAudit.objects.get(league=self.league, action='waiver_processed').actor_id)
        self.assertEqual(RosterEntry.objects.count(), 1)

    def test_system_pauses_for_roster_lock_demo_suspension_disabled_or_inactive_commissioner(self):
        round = self.open()
        submit_claim(self.b, self.players[0], actor=self.second)
        for field, value in [('roster_locked', True), ('is_demo', True), ('archived_at', self.now), ('suspended_at', self.now), ('features', {'waivers': False})]:
            original = getattr(self.policy, field)
            setattr(self.policy, field, value)
            self.policy.save()
            with self.subTest(field=field), self.assertRaises(ValidationError):
                process_due_round(round.pk, now=self.deadline)
            setattr(self.policy, field, original)
            self.policy.save()
        self.first.is_active = False
        self.first.save()
        with self.assertRaises(ValidationError):
            process_due_round(round.pk, now=self.deadline)
        self.assertFalse(RosterEntry.objects.exists())
        self.assertEqual(WaiverClaim.objects.get().status, 'pending')
        self.assertEqual(self.b.waiver_account.remaining, 100)

    def test_bounded_system_command_processes_due_round_without_actor_argument(self):
        round = self.open()
        submit_claim(self.a, self.players[0], actor=self.first)
        with patch('competition.waivers.timezone.now', return_value=self.deadline + dt.timedelta(seconds=1)):
            call_command('process_waivers', due_all=True, limit=1, stdout=io.StringIO())
            call_command('process_waivers', due_all=True, limit=1, stdout=io.StringIO())
        self.assertEqual(RosterEntry.objects.count(), 1)

    def test_closed_league_deadline_form_reports_validation_without_server_error(self):
        self.policy.archived_at = timezone.now()
        self.policy.save()
        self.client.force_login(self.first)
        response = self.client.post(reverse('competition:waiver_open', args=[self.league.pk]),
            {'mode': 'rolling', 'initial_budget': 100, 'timezone_name': 'America/New_York',
             'closes_at': self.deadline.isoformat()})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(self.league.waiver_rounds.exists())
