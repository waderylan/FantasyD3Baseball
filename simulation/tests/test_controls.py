import datetime as dt
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import Client, TestCase, override_settings

from competition.models import League, Team
from simulation.models import Day, Run


MIDDLEWARE = ['django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware', 'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware', 'django.contrib.messages.middleware.MessageMiddleware']


@override_settings(SIMULATION_MODE=True, MIDDLEWARE=MIDDLEWARE)
class SimulationControlTests(TestCase):
    def setUp(self):
        self.run = Run.objects.create(name='controls', season=2026, start_date=dt.date(2026, 1, 1),
            end_date=dt.date(2026, 12, 31), current_at=dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc),
            workspace_path='not-used-by-mocked-view-boundary', config={'conferences': ['sciac'],
            'sports': ['baseball'], 'teams_per_league': 2, 'seed': 2026, 'roster_size': 4,
            'first_week_date': '2026-02-02', 'regular_weeks': 16})
        self.guard = patch('simulation.views.require_simulation_instance', return_value=Path('.local/simulations/controls'))
        self.lookup = patch('simulation.views.current_run', side_effect=lambda: Run.objects.get(pk=self.run.pk))
        self.guard_mock = self.guard.start(); self.lookup.start()
        self.addCleanup(self.guard.stop); self.addCleanup(self.lookup.stop)

    def setup_data(self, **changes):
        return {'start_date': '2026-01-01', 'end_date': '2026-12-31', 'sports': ['baseball', 'softball'],
            'conferences': ['sciac'], 'teams_per_league': 2, 'roster_size': 4, 'seed': 42,
            'first_week_date': '2026-02-02', 'regular_weeks': 16, **changes}

    def test_controls_are_unavailable_in_normal_mode_before_any_catalog_or_network_read(self):
        with override_settings(SIMULATION_MODE=False), self.assertNumQueries(0):
            self.assertEqual(self.client.get('/simulation/').status_code, 404)
        self.guard_mock.assert_not_called()

    def test_remote_clients_cannot_read_or_post_controls(self):
        for method, url in [('get', '/simulation/'), ('post', '/simulation/setup/')]:
            response = getattr(self.client, method)(url, REMOTE_ADDR='203.0.113.9')
            self.assertEqual(response.status_code, 403)

    def test_setup_posts_require_csrf(self):
        self.assertEqual(Client(enforce_csrf_checks=True).post('/simulation/setup/', self.setup_data()).status_code, 403)

    def test_dashboard_reads_only_and_escapes_source_errors(self):
        self.run.error = '<script>bad()</script>'
        self.run.save(update_fields=['error'])
        with patch('urllib.request.OpenerDirector.open', side_effect=AssertionError('Control GET made HTTP')):
            response = self.client.get('/simulation/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Live roster discovery')
        self.assertContains(response, '&lt;script&gt;bad()&lt;/script&gt;')
        self.assertNotContains(response, '<script>bad()</script>')
        self.assertEqual(Run.objects.get(pk=self.run.pk).status, 'new')
        self.assertFalse(Day.objects.exists())

    def test_only_new_runs_can_change_setup_and_invalid_scopes_never_save(self):
        response = self.client.post('/simulation/setup/', self.setup_data(start_date='2026-01-02'))
        self.assertEqual(response.status_code, 302)
        self.run.refresh_from_db()
        self.assertEqual(self.run.config['seed'], 42)
        self.assertEqual(self.run.current_at.astimezone(dt.timezone(dt.timedelta(hours=-5))).date(), dt.date(2026, 1, 2))
        self.assertEqual(self.client.post('/simulation/setup/', self.setup_data(conferences=['not-a-conference'])).status_code, 400)
        self.run.status = 'ready'; self.run.save(update_fields=['status'])
        self.client.post('/simulation/setup/', self.setup_data(seed=99))
        self.run.refresh_from_db()
        self.assertEqual(self.run.config['seed'], 42)

    def test_no_scoring_week_can_start_before_the_draft_date(self):
        response = self.client.post('/simulation/setup/', self.setup_data(start_date='2026-02-02'))
        self.assertEqual(response.status_code, 400)
        self.run.refresh_from_db()
        self.assertEqual(self.run.start_date, dt.date(2026, 1, 1))

    def test_local_view_as_only_accepts_a_current_manager_or_operator(self):
        member = get_user_model().objects.create_user('sim-manager')
        outsider = get_user_model().objects.create_user('unassigned')
        league = League.objects.create(name='Simulation league', commissioner=member, season=2026)
        Team.objects.create(league=league, owner=member, name='Team')
        operator = get_user_model().objects.create_user('sim-operator', is_staff=True, is_superuser=True)
        actors = self.client.get('/simulation/').context['actors']
        self.assertEqual(set(actors), {member, operator})
        self.assertEqual(self.client.post('/simulation/view-as/', {'user_id': outsider.pk}).status_code, 404)
        response = self.client.post('/simulation/view-as/', {'user_id': member.pk})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(int(self.client.session['_auth_user_id']), member.pk)

    def test_report_download_is_scoped_to_a_real_day(self):
        day = Day.objects.create(run=self.run, date=dt.date(2026, 1, 1), status='partial',
            source_summary={'errors': [{'message': 'Missing source'}]})
        response = self.client.get(f'/simulation/days/{day.pk}/report/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['sources']['errors'][0]['message'], 'Missing source')
        self.assertEqual(response['Content-Disposition'], 'attachment; filename="simulation-2026-01-01.json"')
        self.assertEqual(self.client.get('/simulation/days/9999/report/').status_code, 404)

    def test_completed_days_keep_source_gaps_visible(self):
        Day.objects.create(run=self.run, date=dt.date(2026, 1, 1), status='complete',
            source_summary={'status': 'partial', 'errors': [{'kind': 'source', 'error': 'Unmatched player'}]})
        response = self.client.get('/simulation/')
        self.assertContains(response, 'Some source data is missing.')
        self.assertContains(response, 'Source data incomplete')

    def test_post_only_queues_bootstrap_without_calling_the_source_worker(self):
        with patch('simulation.engine.queue_bootstrap') as queued, patch('simulation.engine.bootstrap_run',
                side_effect=AssertionError('Web request ran source HTTP')):
            response = self.client.post('/simulation/action/bootstrap/')
        self.assertEqual(response.status_code, 302)
        queued.assert_called_once_with(self.run.pk)
        self.assertFalse(Day.objects.exists())

    def test_next_day_and_date_range_queue_the_requested_dates(self):
        self.run.status = 'ready'
        self.run.last_completed_date = dt.date(2026, 1, 1)
        self.run.save(update_fields=['status', 'last_completed_date'])
        with patch('simulation.engine.queue_advance') as queued:
            self.client.post('/simulation/action/next/')
            queued.assert_called_once_with(self.run.pk, dt.date(2026, 1, 2))
            queued.reset_mock()
            self.client.post('/simulation/action/advance/', {'until': '2026-03-03'})
            queued.assert_called_once_with(self.run.pk, dt.date(2026, 3, 3))

    def test_partial_approval_and_resume_commit_together(self):
        self.run.status = 'partial'; self.run.save(update_fields=['status'])
        with patch('simulation.engine.resume_run', side_effect=ValidationError('State changed.')):
            self.client.post('/simulation/action/allow-partial/')
        self.run.refresh_from_db()
        self.assertFalse(self.run.config.get('allow_partial_sources', False))
        with patch('simulation.engine.resume_run') as resume:
            self.client.post('/simulation/action/allow-partial/')
        resume.assert_called_once_with(self.run.pk)
        self.run.refresh_from_db()
        self.assertTrue(self.run.config['allow_partial_sources'])

    def test_an_active_worker_cannot_receive_partial_approval_from_an_old_page(self):
        self.run.status, self.run.lease_token = 'partial', 'active-worker'
        self.run.save(update_fields=['status', 'lease_token'])
        with patch('simulation.engine.resume_run') as resume:
            self.client.post('/simulation/action/allow-partial/')
        resume.assert_not_called()
        self.run.refresh_from_db()
        self.assertFalse(self.run.config.get('allow_partial_sources', False))
