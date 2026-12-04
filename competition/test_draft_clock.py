"""Timer lifecycle, system authorization, and serialized turn processing."""
import datetime
import io
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from league.models import Conference, ConferenceMembership, Player, RealTeam
from . import draft_clock, draft_tools, operations, services, tests as core_tests
from .models import Activity, Draft, DraftClock, DraftPick, LeaguePolicy, SiteAudit, Team
from .operations_models import default_features


class DraftClockTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.owner = users.objects.create_user(username='clock-owner')
        cls.friend = users.objects.create_user(username='clock-friend')
        cls.outsider = users.objects.create_user(username='clock-outsider')
        conference = Conference.objects.create(name='Clock conference', slug='clock-conference')
        school = RealTeam.objects.create(name='Clock college', abbreviation='CLOCK', conference=conference)
        ConferenceMembership.objects.create(team=school, conference=conference, season=2026, sport='baseball')
        cls.players = [Player.objects.create(first_name='Player', last_name=str(i), position='IF', season=2026, real_team=school) for i in range(8)]
        cls.league = services.create_league(actor=cls.owner, name='Clock league', season=2026,
            conference_ids=[conference.pk], team_name='Home', roster_size=2)
        cls.home = cls.league.teams.get(owner=cls.owner)
        cls.away = Team.objects.create(league=cls.league, owner=cls.friend, name='Away')

    def policy(self, **values):
        return LeaguePolicy.objects.update_or_create(league=self.league,
            defaults={'features': {**default_features(), 'draft_clock': True}, **values})[0]

    def start(self):
        self.policy()
        draft_clock.configure_clock(self.league, actor=self.owner, timeout_seconds=60)
        return services.start_draft(self.league, actor=self.owner, rounds=2)

    def observe(self):
        clock = DraftClock.objects.get(league=self.league)
        return {'expected_pick': clock.pick_number, 'expected_deadline': clock.deadline}

    def expire(self):
        value = timezone.now() - datetime.timedelta(seconds=1)
        DraftClock.objects.filter(league=self.league).update(deadline=value)
        return self.observe()

    def test_timer_uses_own_queue_without_commissioner_autopick_feature(self):
        self.start()
        draft_tools.queue_player(self.home, self.players[5], actor=self.owner)
        observation = self.expire()
        pick = draft_clock.tick_draft(self.league.pk, **observation)
        self.assertEqual(pick.player_id, self.players[5].pk)
        self.assertEqual(pick.number, 1)
        self.assertIsNone(Activity.objects.filter(kind='draft_clock_pick').get().actor_id)
        audit = SiteAudit.objects.get(action='draft_clock_pick')
        self.assertIsNone(audit.actor_id)
        self.assertEqual(audit.after['source'], 'draft_clock')
        self.assertIsNone(draft_clock.tick_draft(self.league.pk, **observation))
        self.assertEqual(DraftPick.objects.count(), 1)

    def test_next_team_uses_its_queue_and_complete_draft_clears_deadline(self):
        self.start()
        draft_tools.queue_player(self.away, self.players[6], actor=self.friend)
        for number in range(1, 5):
            pick = draft_clock.tick_draft(self.league.pk, **self.expire())
            self.assertEqual(pick.number, number)
            if number == 2:
                self.assertEqual(pick.player_id, self.players[6].pk)
        self.assertEqual(Draft.objects.get().status, 'complete')
        self.assertIsNone(DraftClock.objects.get().deadline)

    def test_no_early_processing_and_manual_pick_resets_timer(self):
        self.start()
        observation = self.observe()
        self.assertIsNone(draft_clock.tick_draft(self.league.pk, **observation))
        services.make_pick(self.league, self.players[0], actor=self.owner, expected_pick=1)
        clock = DraftClock.objects.get()
        self.assertEqual(clock.pick_number, 2)
        self.assertGreaterEqual(clock.deadline, observation['expected_deadline'])
        self.assertIsNone(draft_clock.tick_draft(self.league.pk, now=clock.deadline, **observation))

    def test_pause_preserves_remainder_resume_restores_it(self):
        self.start()
        now = timezone.now()
        DraftClock.objects.update(deadline=now + datetime.timedelta(seconds=23))
        with patch('competition.draft_clock.timezone.now', return_value=now):
            services.pause_draft(self.league, actor=self.owner)
        clock = DraftClock.objects.get()
        self.assertIsNone(clock.deadline)
        self.assertEqual(clock.remaining_seconds, 23)
        later = now + datetime.timedelta(hours=1)
        with patch('competition.draft_clock.timezone.now', return_value=later):
            services.resume_draft(self.league, actor=self.owner)
        self.assertEqual(DraftClock.objects.get().deadline, later + datetime.timedelta(seconds=23))

    def test_undo_pauses_with_fresh_full_timer(self):
        self.start()
        services.make_pick(self.league, self.players[0], actor=self.owner, expected_pick=1)
        operations.undo_pick(self.league, actor=self.owner, expected_pick=2, reason='Wrong player')
        clock = DraftClock.objects.get()
        self.assertEqual((clock.pick_number, clock.remaining_seconds), (1, 60))
        self.assertIsNone(clock.deadline)
        self.assertEqual(Draft.objects.get().status, 'paused')

    def test_configuration_resets_deadline_and_invalidates_old_observation(self):
        self.start()
        stale = self.expire()
        draft_clock.configure_clock(self.league, actor=self.owner, timeout_seconds=120)
        clock = DraftClock.objects.get()
        self.assertGreater(clock.deadline, timezone.now() + datetime.timedelta(seconds=115))
        self.assertIsNone(draft_clock.tick_draft(self.league.pk, now=clock.deadline, **stale))
        services.pause_draft(self.league, actor=self.owner)
        draft_clock.configure_clock(self.league, actor=self.owner, timeout_seconds=90)
        self.assertEqual(DraftClock.objects.get().remaining_seconds, 90)

    def test_disabling_timer_clears_deadline_and_prevents_processing(self):
        self.start()
        stale = self.expire()
        draft_clock.configure_clock(self.league, actor=self.owner, timeout_seconds=0)
        self.assertIsNone(DraftClock.objects.get().deadline)
        self.assertIsNone(draft_clock.tick_draft(self.league.pk, **stale))

    def test_feature_off_demo_archive_suspend_and_inactive_commissioner_block_processing(self):
        self.start()
        observation = self.expire()
        policy = LeaguePolicy.objects.get()
        for field, value in [('is_demo', True), ('archived_at', timezone.now()), ('suspended_at', timezone.now())]:
            setattr(policy, field, value)
            policy.save()
            self.assertIsNone(draft_clock.tick_draft(self.league.pk, **observation))
            setattr(policy, field, False if field == 'is_demo' else None)
            policy.save()
        policy.features['draft_clock'] = False
        policy.save()
        self.assertIsNone(draft_clock.tick_draft(self.league.pk, **observation))
        policy.features['draft_clock'] = True
        policy.save()
        get_user_model().objects.filter(pk=self.owner.pk).update(is_active=False)
        self.assertIsNone(draft_clock.tick_draft(self.league.pk, **observation))
        self.assertFalse(DraftPick.objects.exists())

    def test_settings_require_commissioner_enabled_feature_and_valid_seconds(self):
        for actor in (self.friend, self.outsider):
            with self.assertRaises(PermissionDenied):
                draft_clock.configure_clock(self.league, actor=actor, timeout_seconds=60)
        with self.assertRaises(ValidationError):
            draft_clock.configure_clock(self.league, actor=self.owner, timeout_seconds=60)
        self.policy()
        for value in (True, 14, 3601, -1, '60'):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                draft_clock.configure_clock(self.league, actor=self.owner, timeout_seconds=value)
        self.assertFalse(DraftClock.objects.exists())

    def test_draft_get_does_not_process_expired_timer_and_settings_post_is_scoped(self):
        self.start()
        self.expire()
        self.client.force_login(self.owner)
        response = self.client.get(reverse('competition:draft', args=[self.league.pk]))
        self.assertContains(response, 'automatic pick is pending')
        self.assertFalse(DraftPick.objects.exists())
        url = reverse('competition:draft_clock_settings', args=[self.league.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.client.force_login(self.friend)
        self.assertEqual(self.client.post(url, {'timeout_seconds': 90}).status_code, 403)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.post(url, {'timeout_seconds': 90}).status_code, 404)

    def test_processor_command_is_idempotent_bounded_and_reports_pick(self):
        self.start()
        self.expire()
        output = io.StringIO()
        for _ in range(2):
            call_command('tick_drafts', league=[self.league.pk], stdout=output)
        self.assertEqual(DraftPick.objects.count(), 1)
        self.assertIn('1 timer picks', output.getvalue())
        for options in ({'iterations': 0}, {'iterations': 3601}, {'interval': 0}, {'interval': float('nan')}):
            with self.assertRaises(CommandError):
                call_command('tick_drafts', stdout=io.StringIO(), **options)

    def test_feasible_fallback_preserves_the_last_catcher_for_other_team(self):
        Player.objects.all().delete()
        school = RealTeam.objects.get(abbreviation='CLOCK')
        pool = []
        for position, count in (('C', 2), ('IF', 12), ('OF', 8), ('P', 14)):
            pool.extend(Player.objects.create(first_name=f'{position}{index}', last_name='Pool',
                position=position, season=2026, real_team=school) for index in range(count))
        self.league.roster_size = 18
        self.league.save(update_fields=['roster_size'])
        self.policy()
        draft_clock.configure_clock(self.league, actor=self.owner, timeout_seconds=60)
        services.start_draft(self.league, actor=self.owner, rounds=18)
        services.make_pick(self.league, pool[0], actor=self.owner, expected_pick=1)
        services.make_pick(self.league, pool[2], actor=self.friend, expected_pick=2)
        services.make_pick(self.league, pool[3], actor=self.friend, expected_pick=3)
        draft_tools.queue_player(self.home, pool[1], actor=self.owner)
        pick = draft_clock.tick_draft(self.league.pk, **self.expire())
        self.assertNotEqual(pick.player_id, pool[1].pk)
        self.assertEqual(DraftPick.objects.count(), 4)

    def test_audit_failure_rolls_back_pick_roster_and_deadline(self):
        self.start()
        observation = self.expire()
        with patch('competition.draft_clock.SiteAudit.objects.create', side_effect=RuntimeError('Audit unavailable')):
            with self.assertRaises(RuntimeError):
                draft_clock.tick_draft(self.league.pk, **observation)
        self.assertFalse(DraftPick.objects.exists())
        self.assertFalse(self.league.roster_entries.exists())
        self.assertEqual(DraftClock.objects.get().deadline, observation['expected_deadline'])

    def test_missing_or_malformed_observation_does_not_pick(self):
        self.start()
        observation = self.expire()
        for pick in (None, True, '1', 0):
            self.assertIsNone(draft_clock.tick_draft(self.league.pk, **{**observation, 'expected_pick': pick}))
        self.assertIsNone(draft_clock.tick_draft(self.league.pk, **{**observation, 'expected_deadline': None}))
        self.assertFalse(DraftPick.objects.exists())


class DraftClockConcurrencyTests(TransactionTestCase):
    race = core_tests.SQLiteConcurrencyTests.race

    def setUp(self):
        core_tests.SQLiteConcurrencyTests.setUp(self)
        LeaguePolicy.objects.create(league=self.league, features={**default_features(), 'draft_clock': True})
        draft_clock.configure_clock(self.league, actor=self.owner, timeout_seconds=60)
        services.start_draft(self.league, actor=self.owner, rounds=2)
        self.deadline = timezone.now() - datetime.timedelta(seconds=1)
        DraftClock.objects.filter(league=self.league).update(deadline=self.deadline)

    def tick(self):
        pick = draft_clock.tick_draft(self.league.pk, expected_pick=1, expected_deadline=self.deadline)
        if pick is None:
            raise ValidationError('Observed turn was already consumed.')

    def verify(self, db):
        self.assertEqual(db.execute('SELECT COUNT(*) FROM competition_draftpick').fetchone()[0], 1)
        self.assertEqual(db.execute('SELECT current_pick FROM competition_draft').fetchone()[0], 2)
        self.assertEqual(db.execute('SELECT pick_number FROM competition_draftclock').fetchone()[0], 2)

    def test_two_processors_consume_one_expired_turn(self):
        self.race([self.tick, self.tick], self.verify)

    def test_processor_and_manual_pick_consume_one_expired_turn(self):
        self.race([self.tick, lambda: services.make_pick(self.league, self.players[1], actor=self.owner, expected_pick=1)], self.verify)
