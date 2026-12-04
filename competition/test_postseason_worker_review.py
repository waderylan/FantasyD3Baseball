"""Independent state, frozen score, and background no-op regressions."""
import datetime as dt
import io
from decimal import Decimal
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import transaction
from django.test import TestCase
from django.utils import timezone

from . import draft_clock, notifications, playoffs, scoring, waivers
from .community_models import Notification
from .models import (CoachLineup, CoachRosterEntry, DraftClock, DraftPick, League,
    LeaguePolicy, Lineup, Matchup, RosterEntry, Team, Week)
from .playoff_models import PlayoffMatch, PlayoffTournament
from . import test_league_jobs as job_tests, test_playoffs as playoff_tests
from .waiver_models import WaiverClaim, WaiverRound
from league.models import Coach, RealGame


class PostseasonReviewTests(TestCase):
    setUp = playoff_tests.PlayoffServiceTests.setUp
    logs = playoff_tests.PlayoffServiceTests.logs
    configure = playoff_tests.PlayoffServiceTests.configure
    generate = playoff_tests.PlayoffServiceTests.generate

    def test_preseason_configuration_is_allowed_but_generation_is_blocked(self):
        League.objects.filter(pk=self.league.pk).update(status='setup')
        self.configure(2)
        with self.assertRaisesMessage(ValidationError, 'Start league play'):
            playoffs.generate_bracket(self.league, actor=self.owner, reason='Too early')
        self.assertFalse(PlayoffTournament.objects.exists())
        self.assertFalse(Lineup.objects.exists())

    def test_non_active_league_cannot_process_or_resolve_ties(self):
        tournament = self.generate(2)
        match = tournament.rounds.get().matches.get()
        self.logs(match.round.week, [0] * 8)
        self.today.return_value = dt.date(2026, 5, 25)
        playoffs.process_playoffs(self.league, actor=self.owner, reason='Freeze tied scores')
        League.objects.filter(pk=self.league.pk).update(status='drafting')
        for action in (
            lambda: playoffs.process_playoffs(self.league, actor=self.owner, reason='Not active'),
            lambda: playoffs.resolve_playoff_tie(self.league, match, self.teams[0], actor=self.owner, reason='Not active'),
        ):
            with self.assertRaisesMessage(ValidationError, 'Start league play'):
                action()

    def test_missing_regular_season_participants_cannot_be_seeded(self):
        self.regular.matchups.filter(home=self.teams[6]).delete()
        self.configure(4)
        with self.assertRaisesMessage(ValidationError, 'Every team needs'):
            playoffs.generate_bracket(self.league, actor=self.owner, reason='Missing matchup')
        self.assertFalse(PlayoffTournament.objects.exists())
        self.assertFalse(Lineup.objects.exists())

    def test_playoff_weeks_never_enter_regular_standings_even_with_stray_matchup(self):
        before = [(row['team'].pk, row['wins'], row['losses'], row['ties'], row['points_for'])
                  for row in scoring.standings(self.league)]
        tournament = self.generate(2)
        week = tournament.rounds.get().week
        Matchup.objects.create(week=week, home=self.teams[0], away=self.teams[2])
        self.logs(week, [99, 0, 1, 0, 0, 0, 0, 0])
        self.today.return_value = dt.date(2026, 5, 25)
        after = [(row['team'].pk, row['wins'], row['losses'], row['ties'], row['points_for'])
                 for row in scoring.standings(self.league)]
        self.assertEqual(before, after)

    def test_frozen_coach_score_and_audit_survive_later_catalog_changes(self):
        coach = Coach.objects.create(real_team=self.school, first_name='Review', last_name='Coach')
        CoachRosterEntry.objects.create(league=self.league, team=self.teams[0], coach=coach,
            acquired_at=dt.datetime(2026, 5, 1, tzinfo=dt.timezone.utc))
        tournament = self.generate(2)
        week = tournament.rounds.get().week
        self.logs(week, [0] * 8)
        game = RealGame.objects.get(date=week.start_date)
        game.winner = self.school
        game.save(update_fields=['winner'])
        self.today.return_value = dt.date(2026, 5, 25)
        playoffs.process_playoffs(self.league, actor=self.owner, reason='Reviewed source data and coach win')
        match = tournament.rounds.get().matches.get()
        self.assertEqual(match.home_points, Decimal(str(tournament.rules['scoring']['coach_win'])))
        self.assertEqual(match.score_snapshot['coach_lineups'], [
            {'team_id': self.teams[0].pk, 'coach_id': coach.pk, 'coach__real_team_id': self.school.pk},
            {'team_id': self.teams[2].pk, 'coach_id': None, 'coach__real_team_id': None}])
        original = (match.home_points, match.away_points, match.winner_id, match.score_snapshot)
        game.winner = self.opponent
        game.save(update_fields=['winner'])
        coach.real_team = self.opponent
        coach.save(update_fields=['real_team'])
        self.league.scoring = {**self.league.scoring, 'coach_win': '999'}
        self.league.save(update_fields=['scoring'])
        playoffs.process_playoffs(self.league, actor=self.owner, reason='Repeat processing preserves recorded results')
        match.refresh_from_db()
        self.assertEqual((match.home_points, match.away_points, match.winner_id, match.score_snapshot), original)


class BackgroundNoopReviewTests(TestCase):
    setUp = job_tests.LeagueJobsTests.setUp

    def snapshot(self):
        return {
            'leagues': list(League.objects.order_by('pk').values('pk', 'revision', 'status')),
            'notifications': list(Notification.objects.order_by('pk').values()),
            'claims': list(WaiverClaim.objects.order_by('pk').values()),
            'rounds': list(WaiverRound.objects.order_by('pk').values()),
            'clocks': list(DraftClock.objects.order_by('pk').values()),
            'picks': list(DraftPick.objects.order_by('pk').values()),
            'rosters': list(RosterEntry.objects.order_by('pk').values()),
        }

    def clock_observation(self):
        clock = DraftClock.objects.get(league=self.drafting)
        return {'expected_pick': clock.pick_number, 'expected_deadline': clock.deadline}

    def test_demo_background_entry_points_and_commands_preserve_every_record(self):
        LeaguePolicy.objects.all().update(is_demo=True)
        before = self.snapshot()
        self.assertIsNone(draft_clock.tick_draft(self.drafting.pk, **self.clock_observation()))
        self.assertEqual(notifications.lineup_reminders(self.active, hours=48), 0)
        with self.assertRaises(ValidationError):
            waivers.process_due_round(self.round.pk)
        for command in ('tick_drafts', 'run_league_jobs'):
            call_command(command, stdout=io.StringIO())
        self.assertEqual(self.snapshot(), before)

    def test_disabled_clock_and_stale_turn_do_not_even_increment_revision(self):
        policy = self.drafting.policy
        policy.features['draft_clock'] = False
        policy.save(update_fields=['features'])
        before = self.snapshot()
        self.assertIsNone(draft_clock.tick_draft(self.drafting.pk, **self.clock_observation()))
        self.assertEqual(self.snapshot(), before)
        policy.features['draft_clock'] = True
        policy.save(update_fields=['features'])
        self.assertIsNone(draft_clock.tick_draft(self.drafting.pk,
            **{**self.clock_observation(), 'expected_pick': 999}))
        self.assertEqual(self.snapshot(), before)

    def test_waiver_not_due_and_already_processed_are_read_only(self):
        WaiverRound.objects.filter(pk=self.round.pk).update(closes_at=timezone.now() + dt.timedelta(hours=1))
        before = self.snapshot()
        self.assertTrue(waivers.process_due_round(self.round.pk)['not_due'])
        self.assertEqual(self.snapshot(), before)
        WaiverRound.objects.filter(pk=self.round.pk).update(processed_at=timezone.now())
        before = self.snapshot()
        self.assertTrue(waivers.process_due_round(self.round.pk)['already_processed'])
        self.assertEqual(self.snapshot(), before)

    def test_disabled_and_empty_reminders_are_read_only(self):
        policy = self.active.policy
        policy.features['notifications'] = False
        policy.save(update_fields=['features'])
        before = self.snapshot()
        self.assertEqual(notifications.lineup_reminders(self.active, hours=48), 0)
        self.assertEqual(self.snapshot(), before)
        policy.features['notifications'] = True
        policy.save(update_fields=['features'])
        Week.objects.filter(league=self.active).delete()
        before = self.snapshot()
        self.assertEqual(notifications.lineup_reminders(self.active, hours=48), 0)
        self.assertEqual(self.snapshot(), before)

    def test_noop_rolls_back_its_savepoint_without_erasing_caller_changes(self):
        with transaction.atomic():
            Team.objects.filter(league=self.drafting, owner=self.friend).update(name='Caller change')
            self.assertIsNone(draft_clock.tick_draft(self.drafting.pk,
                **{**self.clock_observation(), 'expected_pick': 999}))
            self.assertTrue(Team.objects.filter(name='Caller change').exists())
        self.assertTrue(Team.objects.filter(name='Caller change').exists())
