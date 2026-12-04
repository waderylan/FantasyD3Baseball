import datetime
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command, CommandError
from django.test import TestCase
from django.utils import timezone

from league.models import Conference, ConferenceMembership, Player, RealTeam
from . import draft_clock, services, waivers
from .community_models import Notification
from .models import DraftClock, LeaguePolicy, Team, Week
from .operations_models import default_features
from .waiver_models import WaiverAccount, WaiverRound


class LeagueJobsTests(TestCase):
    def setUp(self):
        users = get_user_model()
        self.owner = users.objects.create_user(username='jobs-owner')
        self.friend = users.objects.create_user(username='jobs-friend')
        conference = Conference.objects.create(name='Jobs conference', slug='jobs-source')
        school = RealTeam.objects.create(name='Jobs school', abbreviation='JOB', conference=conference)
        ConferenceMembership.objects.create(team=school, conference=conference, season=2026, sport='baseball')
        self.players = [Player.objects.create(real_team=school, season=2026, position='IF',
            first_name=f'Player{i}', last_name='Jobs') for i in range(8)]
        self.drafting = services.create_league(actor=self.owner, name='Draft job', season=2026,
            conference_ids=[conference.pk], team_name='Home', roster_size=1)
        Team.objects.create(league=self.drafting, owner=self.friend, name='Away')
        LeaguePolicy.objects.create(league=self.drafting, features={**default_features(), 'draft_clock': True})
        draft_clock.configure_clock(self.drafting, actor=self.owner, timeout_seconds=15)
        services.start_draft(self.drafting, actor=self.owner, rounds=1)
        DraftClock.objects.filter(league=self.drafting).update(deadline=timezone.now() - datetime.timedelta(seconds=1))
        self.active = services.create_league(actor=self.owner, name='Waiver job', season=2026,
            conference_ids=[conference.pk], team_name='Home', roster_size=1)
        Team.objects.create(league=self.active, owner=self.friend, name='Away')
        self.active.status = 'active'
        self.active.save(update_fields=['status'])
        LeaguePolicy.objects.create(league=self.active, features={**default_features(), 'waivers': True})
        self.round = waivers.open_round(self.active, actor=self.owner,
            closes_at=timezone.now() + datetime.timedelta(hours=1), mode='faab', initial_budget=100)
        waivers.submit_claim(self.active.teams.get(owner=self.friend), self.players[5], actor=self.friend, bid=35)
        WaiverRound.objects.filter(pk=self.round.pk).update(closes_at=timezone.now() - datetime.timedelta(seconds=1))
        tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        Week.objects.create(league=self.active, number=1, start_date=tomorrow, end_date=tomorrow + datetime.timedelta(days=6))

    def run_jobs(self, **options):
        output = StringIO()
        call_command('run_league_jobs', stdout=output, **{'reminder_hours': 48, **options})
        return output.getvalue()

    def test_single_run_processes_real_due_work_and_second_run_is_idempotent(self):
        output = self.run_jobs()
        self.assertIn('1 timer picks; 1 waiver rounds; 2 in-app reminders; 0 errors', output)
        self.assertEqual(self.drafting.draft.picks.count(), 1)
        self.assertEqual(WaiverAccount.objects.get(team__league=self.active, team__owner=self.friend).remaining, 65)
        self.assertEqual(Notification.objects.filter(kind='lineup').count(), 2)
        self.assertIn('0 timer picks; 0 waiver rounds; 0 in-app reminders; 0 errors', self.run_jobs())

    def test_league_selection_limits_every_processor(self):
        self.assertIn('1 timer picks; 0 waiver rounds; 0 in-app reminders', self.run_jobs(league=[self.drafting.pk]))
        self.round.refresh_from_db()
        self.assertIsNone(self.round.processed_at)

    def test_administratively_paused_jobs_do_not_mutate_or_fail_other_leagues(self):
        LeaguePolicy.objects.filter(league=self.active).update(roster_locked=True, suspended_at=timezone.now())
        self.assertIn('1 timer picks; 0 waiver rounds; 0 in-app reminders; 0 errors', self.run_jobs())
        self.assertFalse(self.active.roster_entries.exists())

    def test_invalid_or_unbounded_parameters_are_rejected_before_processing(self):
        for options in ({'iterations': 0}, {'iterations': 3601}, {'interval': float('nan')},
                        {'interval': 31}, {'reminder_hours': 169}, {'league': [999999]}):
            with self.assertRaises(CommandError):
                self.run_jobs(**options)
        self.assertEqual(self.drafting.draft.picks.count(), 0)

    def test_failed_timer_reports_error_while_due_waivers_still_complete(self):
        from django.core.exceptions import ValidationError
        output, errors = StringIO(), StringIO()
        with patch('competition.management.commands.run_league_jobs.tick_draft', side_effect=ValidationError('No legal pick')):
            with self.assertRaises(CommandError):
                call_command('run_league_jobs', stdout=output, stderr=errors)
        self.round.refresh_from_db()
        self.assertIsNotNone(self.round.processed_at)
        self.assertIn('No legal pick', errors.getvalue())
