import datetime as dt
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone

from competition import draft_clock, services, waivers
from competition.forms import LeagueForm
from competition.models import DraftClock, League, LeaguePolicy, LoginThrottle, RosterEntry, Team, Week
from league.models import Conference, ConferenceMembership, Player, RealTeam
from fantasy_baseball import clock
from simulation.middleware import SimulationClockMiddleware
from simulation.models import Run


class BusinessTimeTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user('clock-commissioner')
        self.friend = get_user_model().objects.create_user('clock-friend')
        self.conference = Conference.objects.create(name='Clock', slug='clock')
        school = RealTeam.objects.create(name='School', abbreviation='CLOCK', conference=self.conference)
        ConferenceMembership.objects.create(team=school, conference=self.conference, season=2026, sport='baseball')
        self.players = [Player.objects.create(real_team=school, season=2026, first_name='Player', last_name=str(i), position='IF') for i in range(6)]
        self.instant = timezone.make_aware(dt.datetime(2026, 1, 1, 12))
        with clock.bind(self.instant):
            self.league = League.objects.create(name='Clock', season=2026, commissioner=self.owner, status='active', roster_size=2)
            self.league.conferences.add(self.conference)
            LeaguePolicy.objects.create(league=self.league, features={'draft_clock': True, 'waivers': True})
            self.a = Team.objects.create(league=self.league, owner=self.owner, name='A')
            self.b = Team.objects.create(league=self.league, owner=self.friend, name='B')

    def test_model_defaults_invitation_and_roster_dates_use_business_time_but_auth_does_not(self):
        wall = timezone.now()
        with clock.bind(self.instant):
            self.league.status = 'setup'
            self.league.save(update_fields=['status'])
            invitation = services.create_invitation(self.league, actor=self.owner)
            self.league.status = 'active'
            self.league.save(update_fields=['status'])
            services.add_player(self.a, self.players[0], actor=self.owner)
            throttle = LoginThrottle.objects.create(key='wall-clock')
            user = get_user_model().objects.create_user('wall-clock-user')
            self.assertTrue(invitation.is_valid)
            self.assertEqual(LeagueForm()['season'].value(), 2026)
        self.assertEqual(invitation.created_at, self.instant)
        self.assertEqual(invitation.expires_at, self.instant + dt.timedelta(days=7))
        self.assertEqual(self.league.created_at, self.instant)
        self.assertEqual(RosterEntry.objects.get().acquired_at, self.instant)
        self.assertGreaterEqual(throttle.window_started, wall)
        self.assertGreaterEqual(user.date_joined, wall)

    def test_week_boundary_and_waiver_deadline_follow_the_bound_instant(self):
        week = Week.objects.create(league=self.league, number=1, start_date=dt.date(2026, 1, 2), end_date=dt.date(2026, 1, 8))
        deadline = self.instant + dt.timedelta(hours=1)
        with clock.bind(self.instant):
            with self.assertRaisesMessage(ValidationError, 'not started'):
                services.freeze_week(week)
            round = waivers.open_round(self.league, actor=self.owner, closes_at=deadline)
            waivers.submit_claim(self.a, self.players[1], actor=self.owner)
        with clock.bind(deadline + dt.timedelta(seconds=1)):
            waivers.process_due_round(round.pk)
        self.assertEqual(RosterEntry.objects.get().acquired_at, deadline + dt.timedelta(seconds=1))
        boundary = timezone.make_aware(dt.datetime(2026, 1, 2))
        with clock.bind(boundary):
            services.freeze_week(week)
        week.refresh_from_db()
        self.assertEqual(week.locked_at, boundary)

    def test_draft_timer_uses_domain_time_without_shadowing_clock_records(self):
        self.league.status = 'setup'
        self.league.save(update_fields=['status'])
        with clock.bind(self.instant):
            draft_clock.configure_clock(self.league, actor=self.owner, timeout_seconds=15)
            services.start_draft(self.league, actor=self.owner, rounds=1)
            timer = DraftClock.objects.get()
            observation = {'expected_pick': timer.pick_number, 'expected_deadline': timer.deadline}
            self.assertEqual(timer.deadline, self.instant + dt.timedelta(seconds=15))
            self.assertIsNone(draft_clock.tick_draft(self.league.pk, **observation))
        with clock.bind(self.instant + dt.timedelta(seconds=16)):
            pick = draft_clock.tick_draft(self.league.pk, **observation)
        self.assertEqual(pick.created_at, self.instant + dt.timedelta(seconds=16))


class ClockMiddlewareTests(TestCase):
    @override_settings(SIMULATION_MODE=True)
    def test_demo_urls_and_seed_command_cannot_create_fictional_source_rows(self):
        with self.assertNumQueries(0), self.assertRaisesMessage(CommandError, 'cannot be created'):
            call_command('seed_demo')
        with patch('simulation.middleware.require_simulation_instance'):
            for path in ('/demo', '/demo/', '/demo/switch/', '/demo/exit/'):
                request = RequestFactory().get(path, REMOTE_ADDR='127.0.0.1', HTTP_HOST='localhost')
                with self.assertNumQueries(0):
                    result = SimulationClockMiddleware(lambda request: self.fail('Demo route must not execute'))(request)
                self.assertEqual(result.status_code, 404)

    def test_normal_mode_makes_no_clock_query_and_rejects_client_time_override(self):
        def response(request):
            return HttpResponse(str(clock.localdate()))
        request = RequestFactory().get('/', HTTP_X_SIMULATED_DATE='2000-01-01')
        with self.assertNumQueries(0):
            result = SimulationClockMiddleware(response)(request)
        self.assertEqual(result.content.decode(), str(timezone.localdate()))

    @override_settings(SIMULATION_MODE=True)
    def test_one_committed_instant_per_request_and_nonloopback_is_forbidden(self):
        instant = timezone.make_aware(dt.datetime(2026, 2, 3, 12))
        run = Run.objects.create(name='middleware', season=2026, start_date=dt.date(2026, 1, 1), end_date=dt.date(2026, 12, 31), current_at=instant)
        observed = []
        def response(request):
            observed.extend([clock.now(), clock.now(), request.simulation_run.pk, request.simulation_current_at])
            return HttpResponse('ok')
        with patch('simulation.middleware.require_simulation_instance'), patch('simulation.isolation.require_simulation_instance'):
            request = RequestFactory().get('/', REMOTE_ADDR='127.0.0.1', HTTP_HOST='localhost', HTTP_X_SIMULATED_DATE='2000-01-01')
            with self.assertNumQueries(1):
                self.assertEqual(SimulationClockMiddleware(response)(request).status_code, 200)
            self.assertEqual(SimulationClockMiddleware(response)(RequestFactory().get('/', REMOTE_ADDR='203.0.113.9', HTTP_HOST='localhost')).status_code, 403)
            self.assertEqual(SimulationClockMiddleware(response)(RequestFactory().get('/', REMOTE_ADDR='127.0.0.1', HTTP_HOST='attacker.example')).status_code, 403)
        self.assertEqual(observed, [instant, instant, run.pk, instant])
