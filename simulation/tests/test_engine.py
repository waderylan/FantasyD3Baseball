import datetime as dt
import json
import tempfile
import types
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TransactionTestCase
from django.utils import timezone

from fantasy_baseball import clock
from simulation import engine
from simulation.events import perform_action
from simulation.models import ActionEvent, Day, Run


class EngineTests(TransactionTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        self.run = Run.objects.create(name='test', season=2026, start_date=dt.date(2026, 1, 1), end_date=dt.date(2026, 1, 3),
            current_at=timezone.make_aware(dt.datetime(2026, 1, 1)), workspace_path=str(self.root),
            config={'conferences': ['liberty'], 'sports': ['baseball'], 'allow_partial_sources': False})
        self.guard = patch('simulation.isolation.require_simulation_instance', return_value=self.root)
        self.guard.start(); self.addCleanup(self.guard.stop)
        for name in ('simulation.engine.require_simulation_instance', 'simulation.events.require_simulation_instance'):
            guard = patch(name, return_value=self.root)
            guard.start(); self.addCleanup(guard.stop)
        self.calls = []
        def callback(name, result=None):
            def invoke(run, *args, **kwargs):
                from django.db import connection
                self.assertFalse(connection.in_atomic_block, name)
                self.calls.append((name, clock.now()))
                return result or {'status': 'ok'}
            return invoke
        source = types.ModuleType('simulation.source_pipeline')
        source.bootstrap_sources = callback('bootstrap_sources')
        source.ingest_source_day = callback('sources')
        managers = types.ModuleType('simulation.managers')
        managers.bootstrap_managers = callback('bootstrap_managers', {'league_ids': [12]})
        managers.before_day = callback('before')
        managers.after_day = callback('after')
        checks = types.ModuleType('simulation.checks')
        checks.check_run = callback('checks', {'ok': True, 'status': 'passed', 'failures': []})
        modules = patch.dict('sys.modules', {'simulation.source_pipeline': source, 'simulation.managers': managers, 'simulation.checks': checks})
        modules.start(); self.addCleanup(modules.stop)
        self.source, self.managers, self.checks = source, managers, checks
        jobs = patch('simulation.engine._jobs', side_effect=lambda: self.calls.append(('jobs', clock.now())) or {})
        jobs.start(); self.addCleanup(jobs.stop)

    def prepare(self):
        engine.queue_bootstrap(self.run.pk)
        engine.bootstrap_run(self.run.pk)
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, 'ready')
        self.calls.clear()

    def test_daily_phase_order_clock_and_checkpoint_are_idempotent(self):
        self.prepare()
        engine.queue_advance(self.run.pk, dt.date(2026, 1, 1))
        result = engine.advance_batch(self.run.pk)
        self.assertEqual(result, {'completed_days': 1, 'status': 'ready'})
        self.assertEqual([name for name, _ in self.calls], ['jobs', 'before', 'sources', 'jobs', 'after', 'checks'])
        self.assertEqual([timezone.localtime(instant).hour for _, instant in self.calls[:2]], [0, 9])
        self.assertTrue(all(timezone.localtime(instant).time() == dt.time(23, 59, 59) for _, instant in self.calls[2:]))
        self.assertEqual(Day.objects.get().status, 'complete')
        self.run.refresh_from_db()
        self.assertEqual(self.run.last_completed_date, dt.date(2026, 1, 1))
        self.assertEqual(self.run.manager_summary['league_ids'], [12])
        self.calls.clear()
        self.assertEqual(engine.advance_batch(self.run.pk)['completed_days'], 0)
        self.assertEqual(self.calls, [])

    def test_partial_sources_stop_before_actions_and_resume_without_clock_rewind(self):
        self.prepare()
        engine.queue_advance(self.run.pk, dt.date(2026, 1, 1))
        self.source.ingest_source_day = lambda *args, **kwargs: {'status': 'partial', 'errors': ['unavailable box']}
        self.assertEqual(engine.advance_batch(self.run.pk)['status'], 'partial')
        self.run.refresh_from_db()
        instant = self.run.current_at
        self.assertIsNone(self.run.last_completed_date)
        self.assertEqual(Day.objects.get().phase, 'sources')
        self.assertNotIn('after', [name for name, _ in self.calls])
        self.source.ingest_source_day = lambda *args, **kwargs: {'status': 'ok'}
        self.calls.clear()
        engine.resume_run(self.run.pk)
        self.assertEqual(engine.advance_batch(self.run.pk)['completed_days'], 1)
        self.run.refresh_from_db()
        self.assertEqual(self.run.current_at, instant)
        self.assertEqual([name for name, _ in self.calls], ['jobs', 'after', 'checks'])

    def test_partial_bootstrap_blocks_managers_until_explicit_resume(self):
        self.source.bootstrap_sources = lambda *args: {'status': 'partial', 'errors': ['missing roster']}
        engine.queue_bootstrap(self.run.pk)
        engine.bootstrap_run(self.run.pk)
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, 'partial')
        self.assertEqual(self.calls, [])
        self.source.bootstrap_sources = lambda *args: {'status': 'ok'}
        engine.resume_run(self.run.pk)
        engine.bootstrap_run(self.run.pk)
        self.assertEqual([name for name, _ in self.calls], ['bootstrap_managers', 'checks'])

    def test_failed_checker_keeps_checkpoint_unfinished_and_retries_only_checker(self):
        self.prepare()
        engine.queue_advance(self.run.pk, dt.date(2026, 1, 1))
        self.checks.check_run = lambda *args: {'ok': False, 'failures': [{'code': 'tenant_leak'}]}
        with self.assertRaises(ValidationError):
            engine.advance_batch(self.run.pk)
        self.assertEqual(Day.objects.get().phase, 'checks')
        self.assertEqual(Day.objects.get().status, 'failed')
        self.run.refresh_from_db()
        self.assertIsNone(self.run.last_completed_date)
        self.assertEqual(self.run.status, 'failed')
        self.calls.clear()
        self.checks.check_run = lambda *args: {'ok': True, 'failures': []}
        engine.resume_run(self.run.pk)
        self.assertEqual(engine.advance_batch(self.run.pk)['completed_days'], 1)
        self.assertEqual(self.calls, [])

    def test_failed_source_stage_blocks_even_with_partial_coverage_permission(self):
        self.prepare()
        self.run.config['allow_partial_sources'] = True
        self.run.save(update_fields=['config'])
        self.source.ingest_source_day = lambda *args, **kwargs: {'status': 'failed', 'errors': ['application invariant']}
        engine.queue_advance(self.run.pk, self.run.start_date)
        self.assertEqual(engine.advance_batch(self.run.pk)['status'], 'failed')
        self.assertEqual(Day.objects.get().status, 'failed')
        self.assertNotIn('after', [name for name, _ in self.calls])

    def test_pause_and_exclusive_os_lease_prevent_another_worker(self):
        self.prepare()
        engine.queue_advance(self.run.pk, dt.date(2026, 1, 3))
        with engine._lease(self.run.pk):
            with self.assertRaises(engine.SimulationBusy):
                engine.advance_batch(self.run.pk)
        engine.pause_run(self.run.pk)
        self.assertEqual(engine.advance_batch(self.run.pk)['completed_days'], 0)
        engine.resume_run(self.run.pk)
        self.assertEqual(engine.advance_batch(self.run.pk, max_days=3), {'completed_days': 3, 'status': 'complete'})
        self.assertEqual(Day.objects.count(), 3)

    def test_startup_recovers_crashed_paused_lease_but_never_steals_active_worker(self):
        self.prepare()
        engine.queue_advance(self.run.pk, self.run.start_date)
        day = Day.objects.create(run=self.run, date=self.run.start_date, status='running', phase='sources')
        end = timezone.make_aware(dt.datetime(2026, 1, 1, 23, 59, 59))
        Run.objects.filter(pk=self.run.pk).update(lease_token='dead-process', pause_requested=True, current_at=end)
        self.assertEqual(engine.recover_worker_state(self.run.pk), {'recovered': True, 'busy': False})
        self.run.refresh_from_db(); day.refresh_from_db()
        self.assertEqual((self.run.status, self.run.lease_token, self.run.current_at, day.phase), ('paused', '', end, 'sources'))
        with engine._lease(self.run.pk):
            self.assertEqual(engine.recover_worker_state(self.run.pk), {'recovered': False, 'busy': True})
        with patch('simulation.engine._lease', side_effect=AssertionError('Idle recovery must not write')):
            self.assertEqual(engine.recover_worker_state(self.run.pk), {'recovered': False, 'busy': False})

    def test_pause_during_final_check_is_acknowledged_when_the_batch_releases_its_lease(self):
        self.prepare()
        engine.queue_advance(self.run.pk, self.run.end_date)
        def check_and_pause(run, date):
            engine.pause_run(run.pk)
            return {'ok': True, 'status': 'passed', 'failures': []}
        self.checks.check_run = check_and_pause
        self.assertEqual(engine.advance_batch(self.run.pk), {'completed_days': 1, 'status': 'paused'})
        self.run.refresh_from_db()
        self.assertEqual((self.run.lease_token, self.run.last_completed_date), ('', self.run.start_date))
        self.assertEqual(Day.objects.get().status, 'complete')
        self.assertEqual(engine.advance_batch(self.run.pk)['completed_days'], 0)
        engine.resume_run(self.run.pk)
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, 'running')

    def test_resuming_an_already_completed_target_waits_for_another_queued_date(self):
        self.prepare()
        engine.queue_advance(self.run.pk, self.run.start_date)
        engine.advance_batch(self.run.pk)
        engine.pause_run(self.run.pk)
        resumed = engine.resume_run(self.run.pk)
        self.assertEqual(resumed.status, 'ready')
        self.assertEqual(resumed.last_completed_date, self.run.start_date)

    def test_final_day_evidence_failure_resumes_as_complete_without_repeating_finished_days(self):
        self.prepare()
        engine.queue_advance(self.run.pk, self.run.end_date)
        def log_failure(run, event, **data):
            if event == 'day_complete' and data.get('date') == self.run.end_date:
                raise OSError('Final evidence write needs repair')
        with patch('simulation.engine._log', side_effect=log_failure):
            with self.assertRaisesMessage(OSError, 'Final evidence write'):
                engine.advance_batch(self.run.pk, max_days=3)
        self.run.refresh_from_db()
        instant = self.run.current_at
        self.assertEqual(self.run.status, 'failed')
        self.assertEqual(Day.objects.filter(status='complete').count(), 3)
        resumed = engine.resume_run(self.run.pk)
        self.assertEqual((resumed.status, resumed.error, resumed.pause_requested), ('complete', '', False))
        self.assertEqual((resumed.current_at, resumed.last_completed_date), (instant, self.run.end_date))
        self.assertEqual(engine.advance_batch(self.run.pk)['completed_days'], 0)

    def test_worker_keeps_controls_available_after_persisted_failure_then_explicit_resume(self):
        self.prepare()
        engine.queue_advance(self.run.pk, self.run.start_date)
        def broken_checker(*args):
            raise ValueError('Checker failure requires review')
        self.checks.check_run = broken_checker
        def operator_resume(_interval):
            self.run.refresh_from_db()
            self.assertEqual(self.run.status, 'failed')
            self.assertIsNone(self.run.last_completed_date)
            self.assertEqual(Day.objects.get().phase, 'checks')
            self.checks.check_run = lambda *args: {'ok': True, 'failures': []}
            engine.resume_run(self.run.pk)
        output, errors = StringIO(), StringIO()
        module = 'simulation.management.commands.simulation_worker'
        with patch(module + '.require_simulation_instance', return_value=self.root), patch(module + '.time.sleep', side_effect=operator_resume):
            call_command('simulation_worker', iterations=2, interval=.1, stdout=output, stderr=errors)
        self.assertIn('Checker failure requires review', errors.getvalue())
        self.assertIn('Checkpoint preserved', errors.getvalue())
        self.assertIn('1 days completed; ready', output.getvalue())
        self.assertEqual(Day.objects.get().status, 'complete')
        self.assertEqual([name for name, _ in self.calls], ['jobs', 'before', 'sources', 'jobs', 'after'])

    def test_worker_does_not_retry_persisted_failure_or_hide_unpersisted_isolation_errors(self):
        self.prepare()
        engine.queue_advance(self.run.pk, self.run.start_date)
        self.checks.check_run = lambda *args: (_ for _ in ()).throw(ValueError('Needs operator repair'))
        module = 'simulation.management.commands.simulation_worker'
        with patch(module + '.require_simulation_instance', return_value=self.root), patch(module + '.time.sleep'):
            call_command('simulation_worker', iterations=2, interval=.1, stdout=StringIO(), stderr=StringIO())
        self.assertEqual([name for name, _ in self.calls].count('sources'), 1)
        self.assertEqual(Day.objects.get().status, 'failed')
        engine.resume_run(self.run.pk)
        with patch(module + '.require_simulation_instance', return_value=self.root), \
                patch(module + '.advance_batch', side_effect=ImproperlyConfigured('Marker invalid')):
            with self.assertRaisesMessage(CommandError, 'Marker invalid'):
                call_command('simulation_worker', stdout=StringIO(), stderr=StringIO())

    def test_pending_cli_target_does_not_resume_a_failed_final_bootstrap_phase(self):
        module = 'simulation.management.commands.simulation_worker'
        def log_failure(run, event, **data):
            if event == 'bootstrap_phase' and data.get('phase') == 'checks':
                raise OSError('Evidence write failed after preparation')
        with patch(module + '.require_simulation_instance', return_value=self.root), \
                patch(module + '.time.sleep'), patch('simulation.engine._log', side_effect=log_failure):
            call_command('simulation_worker', bootstrap=True, until=self.run.start_date, iterations=2,
                         interval=.1, stdout=StringIO(), stderr=StringIO())
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, 'failed')
        self.assertEqual(self.run.config['_bootstrap_phase'], 'done')
        self.assertIsNone(self.run.requested_until)
        self.assertFalse(Day.objects.exists())

    def test_action_retry_key_commits_once_and_exception_rolls_back_domain_action(self):
        day = self.run.start_date
        def create_user():
            user = get_user_model().objects.create(username='action-user')
            return {'user_id': user.pk, 'http_status': 302}
        with clock.bind(self.run.current_at):
            result = perform_action(self.run, 'register-user', create_user, date=day, phase='bootstrap', payload={'name': 'action-user'})
            self.assertEqual(perform_action(self.run, 'register-user', lambda: self.fail('Repeated callback'),
                date=day, phase='bootstrap', payload={'name': 'action-user'}), result)
            with self.assertRaises(ValidationError):
                perform_action(self.run, 'register-user', create_user, date=day, phase='bootstrap', payload={'name': 'changed'})
            def failing():
                get_user_model().objects.create(username='rolled-back')
                raise ValueError('expected failure')
            with self.assertRaises(ValueError):
                perform_action(self.run, 'failed-action', failing, date=day, phase='bootstrap')
        self.assertEqual(ActionEvent.objects.count(), 1)
        self.assertFalse(get_user_model().objects.filter(username='rolled-back').exists())
        self.assertEqual(ActionEvent.objects.get().simulated_at, self.run.current_at)

    def test_invalid_advance_targets_cannot_skip_setup_or_move_backward(self):
        with self.assertRaises(ValidationError):
            engine.queue_advance(self.run.pk, self.run.start_date)
        self.prepare()
        for target in ('bad', dt.date(2025, 12, 31), dt.date(2026, 1, 4)):
            with self.assertRaises(ValidationError):
                engine.queue_advance(self.run.pk, target)
