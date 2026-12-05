import datetime as dt
import json
import tempfile
import types
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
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
