import datetime as dt
import time

from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand, CommandError

from simulation.engine import (SimulationBusy, advance_batch, bootstrap_run, queue_advance, queue_bootstrap, recover_worker_state)
from simulation.isolation import current_run, require_simulation_instance
from simulation.models import Run


class Command(BaseCommand):
    help = 'Process a bounded batch of queued live-source simulation work in its marked instance.'

    def add_arguments(self, parser):
        parser.add_argument('--iterations', type=int, default=1)
        parser.add_argument('--interval', type=float, default=1)
        parser.add_argument('--max-days', type=int, default=1)
        parser.add_argument('--bootstrap', action='store_true')
        parser.add_argument('--until', type=dt.date.fromisoformat)

    def _job(self, run_id, callback, **kwargs):
        try:
            return callback(run_id, **kwargs)
        except (SimulationBusy, ImproperlyConfigured):
            raise
        except Exception:
            # The engine has already stopped this run and saved its checkpoint.
            # Keep the local control page reachable so the operator can inspect
            # the error and explicitly resume after fixing it.
            run = Run.objects.get(pk=run_id)
            if run.status != Run.Status.FAILED or not run.error:
                raise
            self.stderr.write(f'Simulation failed: {run.error}\n'
                              'Checkpoint preserved. Review the error, then resume from the control page.')
            return None

    def handle(self, *args, **options):
        require_simulation_instance()
        if not 1 <= options['iterations'] <= 100000 or not .1 <= options['interval'] <= 30 or not 1 <= options['max_days'] <= 31:
            raise CommandError('Use 1-100000 iterations, 0.1-30 seconds, and 1-31 days per batch.')
        run = current_run()
        if run is None:
            raise CommandError('Initialize a run before starting the worker.')
        recover_worker_state(run.pk)
        try:
            if options['bootstrap']:
                queue_bootstrap(run.pk)
            pending_until = options['until']
            for iteration in range(options['iterations']):
                run.refresh_from_db()
                try:
                    if run.status == Run.Status.BOOTSTRAP and not run.pause_requested:
                        self._job(run.pk, bootstrap_run)
                        run.refresh_from_db()
                    if (pending_until and run.config.get('_bootstrap_phase') == 'done'
                            and run.status in (Run.Status.READY, Run.Status.RUNNING) and not run.pause_requested):
                        queue_advance(run.pk, pending_until)
                        pending_until = None
                        run.refresh_from_db()
                    if run.status == Run.Status.RUNNING and not run.pause_requested:
                        result = self._job(run.pk, advance_batch, max_days=options['max_days'])
                        if result is not None:
                            self.stdout.write(f'{result["completed_days"]} days completed; {result["status"]}.')
                except SimulationBusy:
                    pass
                if iteration + 1 < options['iterations']:
                    time.sleep(options['interval'])
        except Exception as exc:
            raise CommandError(f'Simulation stopped: {exc}') from exc
