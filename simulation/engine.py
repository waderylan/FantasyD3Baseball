"""Bounded daily orchestration with durable phases and an exclusive worker lease."""
import datetime as dt
import json
import uuid
from contextlib import contextmanager

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import transaction
from django.utils import timezone

from fantasy_baseball import clock
from simulation.isolation import artifact_directory, require_simulation_instance
from simulation.models import Day, Run

PHASES = ('morning_jobs', 'before_actions', 'close_day', 'sources', 'evening_jobs', 'after_actions', 'checks', 'complete')


class SimulationBusy(ValidationError):
    pass


def _locked_run(run_id):
    return Run.objects.select_for_update().get(pk=run_id)


def _save(run, **fields):
    for name, value in fields.items():
        if name == 'current_at' and value < run.current_at:
            raise ValidationError('Simulation time cannot move backward.')
        setattr(run, name, value)
    run.updated_at = timezone.now()
    run.save(update_fields=[*fields, 'updated_at'])
    return run


def _owned(run_id, token):
    run = _locked_run(run_id)
    if run.lease_token != token:
        raise SimulationBusy('Another worker owns this simulation.')
    return run


def _log(run, event, **data):
    path = artifact_directory(run) / 'engine.jsonl'
    with path.open('a', encoding='utf-8') as stream:
        stream.write(json.dumps({'event': event, 'wall_at': timezone.now().isoformat(),
            'current_at': run.current_at.isoformat(), **data}, default=str, allow_nan=False) + '\n')


@contextmanager
def _lease(run_id):
    require_simulation_instance()
    if transaction.get_connection().in_atomic_block:
        raise ValidationError('Simulation workers cannot run inside a database transaction.')
    run = Run.objects.get(pk=run_id)
    stream = (artifact_directory(run) / 'worker.lock').open('a+b')
    locked = False
    try:
        stream.seek(0, 2)
        if not stream.tell():
            stream.write(b'0')
            stream.flush()
        stream.seek(0)
        try:
            if __import__('os').name == 'nt':
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise SimulationBusy('A simulation worker is already active.') from exc
        locked = True
        token = uuid.uuid4().hex
        with transaction.atomic():
            run = _locked_run(run_id)
            _save(run, lease_token=token, lease_expires_at=timezone.now() + dt.timedelta(hours=1))
        try:
            yield token
        finally:
            with transaction.atomic():
                run = _locked_run(run_id)
                if run.lease_token == token:
                    fields = {'lease_token': '', 'lease_expires_at': None}
                    # A pause can arrive after the final per-phase check. Once
                    # this batch stops, acknowledge it before releasing the OS
                    # lock so an idle worker cannot leave the controls busy.
                    if run.pause_requested and run.status not in (Run.Status.COMPLETE, Run.Status.FAILED, Run.Status.PARTIAL):
                        fields['status'] = Run.Status.PAUSED
                    _save(run, **fields)
    finally:
        if locked:
            stream.seek(0)
            if __import__('os').name == 'nt':
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        stream.close()


def queue_bootstrap(run_id):
    require_simulation_instance()
    with transaction.atomic():
        run = _locked_run(run_id)
        if run.days.exists() or run.config.get('_bootstrap_phase') == 'done':
            raise ValidationError('This simulation is already prepared.')
        config = {**run.config, '_bootstrap_requested': True}
        config.setdefault('_bootstrap_phase', 'sources')
        return _save(run, config=config, status=Run.Status.BOOTSTRAP, pause_requested=False, error='')


def queue_advance(run_id, until):
    require_simulation_instance()
    if isinstance(until, str):
        try:
            until = dt.date.fromisoformat(until)
        except ValueError as exc:
            raise ValidationError('Select a valid target date.') from exc
    with transaction.atomic():
        run = _locked_run(run_id)
        if type(until) is not dt.date or not run.start_date <= until <= run.end_date:
            raise ValidationError('Target date must be within the simulation window.')
        if run.config.get('_bootstrap_phase') != 'done':
            raise ValidationError('Prepare the simulation before advancing days.')
        if run.last_completed_date and until <= run.last_completed_date:
            raise ValidationError('Target date must be after the last completed day.')
        return _save(run, requested_until=until, pause_requested=False, status=Run.Status.RUNNING, error='')


def pause_run(run_id):
    require_simulation_instance()
    with transaction.atomic():
        run = _locked_run(run_id)
        if run.status == Run.Status.COMPLETE:
            return run
        fields = {'pause_requested': True}
        if not run.lease_token:
            fields['status'] = Run.Status.PAUSED
        return _save(run, **fields)


def resume_run(run_id):
    require_simulation_instance()
    with transaction.atomic():
        run = _locked_run(run_id)
        if run.status == Run.Status.COMPLETE:
            return run
        if run.config.get('_bootstrap_phase') != 'done':
            return _save(run, status=Run.Status.BOOTSTRAP, pause_requested=False, error='',
                         config={**run.config, '_bootstrap_requested': True})
        if run.last_completed_date and run.last_completed_date >= run.end_date:
            return _save(run, status=Run.Status.COMPLETE, pause_requested=False, error='')
        next_date = run.start_date if run.last_completed_date is None else run.last_completed_date + dt.timedelta(days=1)
        status = Run.Status.RUNNING if run.requested_until and next_date <= run.requested_until else Run.Status.READY
        return _save(run, status=status, pause_requested=False, error='')


def recover_worker_state(run_id):
    """At worker startup, clear a crashed lease only after taking its OS lock."""
    require_simulation_instance()
    if not Run.objects.filter(pk=run_id).exclude(lease_token='').exists():
        return {'recovered': False, 'busy': False}
    try:
        with _lease(run_id) as token:
            with transaction.atomic():
                run = _owned(run_id, token)
                if run.pause_requested and run.status != Run.Status.COMPLETE:
                    _save(run, status=Run.Status.PAUSED)
            _log(run, 'worker_lease_recovered', pause_requested=run.pause_requested)
        return {'recovered': True, 'busy': False}
    except SimulationBusy:
        return {'recovered': False, 'busy': True}


def _is_partial(result):
    return result.get('status', 'ok') not in ('ok', 'complete')


def _check_result(result):
    if result.get('status') in ('failed', 'error') or result.get('ok') is False or result.get('failures'):
        raise ValidationError('Simulation invariant checks failed: ' + json.dumps(result, default=str)[:4000])


def _paused(run_id, token):
    with transaction.atomic():
        run = _owned(run_id, token)
        if run.pause_requested:
            _save(run, status=Run.Status.PAUSED)
            return True
    return False


def bootstrap_run(run_id):
    from simulation.source_pipeline import bootstrap_sources
    from simulation.managers import bootstrap_managers
    from simulation.checks import check_run
    with _lease(run_id) as token:
        try:
            while True:
                if _paused(run_id, token):
                    return Run.objects.get(pk=run_id)
                run = Run.objects.get(pk=run_id)
                phase = run.config.get('_bootstrap_phase', 'sources')
                if phase == 'done':
                    return run
                with transaction.atomic():
                    _save(_owned(run_id, token), status=Run.Status.BOOTSTRAP, error='')
                with clock.bind(run.current_at):
                    if phase == 'sources':
                        result, next_phase = bootstrap_sources(run), 'managers'
                    elif phase == 'managers':
                        result, next_phase = bootstrap_managers(run), 'checks'
                    elif phase == 'checks':
                        result, next_phase = check_run(run, run.start_date), 'done'
                        _check_result(result)
                    else:
                        raise ValidationError('Unknown simulation preparation phase.')
                with transaction.atomic():
                    run = _owned(run_id, token)
                    fields = {dict(sources='source_summary', managers='manager_summary', checks='check_summary')[phase]: result}
                    if phase == 'sources' and _is_partial(result) and (result.get('status') == 'failed' or not run.config.get('allow_partial_sources', False)):
                        status = Run.Status.FAILED if result.get('status') == 'failed' else Run.Status.PARTIAL
                        _save(run, **fields, status=status, error='Live roster discovery needs review.')
                        _log(run, 'bootstrap_partial', phase=phase, summary=result)
                        return run
                    config = {**run.config, '_bootstrap_phase': next_phase}
                    if next_phase == 'done':
                        config['_bootstrap_requested'] = False
                    _save(run, **fields, config=config, status=Run.Status.READY if next_phase == 'done' else Run.Status.BOOTSTRAP)
                _log(run, 'bootstrap_phase', phase=phase, summary=result)
        except Exception as exc:
            with transaction.atomic():
                run = _save(_owned(run_id, token), status=Run.Status.FAILED, error=str(exc)[:8000])
            _log(run, 'bootstrap_failed', error=str(exc))
            raise


def _jobs():
    from competition.models import Week
    from competition.services import freeze_week
    from django.db.models import Q
    weeks = Week.objects.filter(start_date__lte=clock.localdate(), locked_at__isnull=True).exclude(
        Q(league__policy__is_demo=True) | Q(league__policy__archived_at__isnull=False) | Q(league__policy__suspended_at__isnull=False))
    for week in weeks.select_related('league').order_by('pk'):
        freeze_week(week)
    from io import StringIO
    output = StringIO()
    call_command('run_league_jobs', iterations=1, interval=1, stdout=output)
    return {'summary': output.getvalue().strip()}


def _phase(run_id, token, day, phase):
    from simulation.source_pipeline import ingest_source_day
    from simulation.managers import before_day, after_day
    from simulation.checks import check_run
    run = Run.objects.get(pk=run_id)
    if phase == 'before_actions':
        # Boundary snapshots precede manager changes by a real interval. Giving
        # both the same instant would make a later drop appear released exactly
        # at the snapshot's ownership cutoff during historical reconstruction.
        morning = timezone.make_aware(dt.datetime.combine(day.date, dt.time(9)))
        with transaction.atomic():
            run = _save(_owned(run_id, token), current_at=max(run.current_at, morning))
    if phase == 'close_day':
        instant = timezone.make_aware(dt.datetime.combine(day.date, dt.time(23, 59, 59)))
        with transaction.atomic():
            _save(_owned(run_id, token), current_at=instant)
        return {}
    with clock.bind(run.current_at):
        if phase in ('morning_jobs', 'evening_jobs'):
            return _jobs()
        if phase == 'before_actions':
            return before_day(run, day.date)
        if phase == 'sources':
            return ingest_source_day(run, day.date, retry_failed=True)
        if phase == 'after_actions':
            return after_day(run, day.date)
        if phase == 'checks':
            result = check_run(run, day.date)
            _check_result(result)
            return result
    raise ValidationError('Unknown simulation day phase.')


def advance_batch(run_id, *, max_days=1):
    if type(max_days) is not int or not 1 <= max_days <= 31:
        raise ValidationError('A worker batch must contain 1-31 days.')
    completed = 0
    with _lease(run_id) as token:
        try:
            for _ in range(max_days):
                run = Run.objects.get(pk=run_id)
                if run.pause_requested or run.status in (Run.Status.PAUSED, Run.Status.PARTIAL, Run.Status.FAILED, Run.Status.COMPLETE):
                    if run.pause_requested:
                        _paused(run_id, token)
                    break
                if run.config.get('_bootstrap_phase') != 'done' or not run.requested_until:
                    break
                date = run.start_date if run.last_completed_date is None else run.last_completed_date + dt.timedelta(days=1)
                if date > min(run.end_date, run.requested_until):
                    break
                with transaction.atomic():
                    run = _owned(run_id, token)
                    day, _ = Day.objects.get_or_create(run=run, date=date, defaults={'phase': PHASES[0]})
                    if day.status == 'complete':
                        raise ValidationError('Day checkpoint and run progress disagree.')
                    if not day.phase:
                        day.phase = PHASES[0]
                    day.status, day.error = 'running', ''
                    day.save(update_fields=['phase', 'status', 'error'])
                    morning = timezone.make_aware(dt.datetime.combine(date, dt.time.min))
                    _save(run, status=Run.Status.RUNNING, current_at=max(run.current_at, morning), error='')
                while day.phase != 'complete':
                    if _paused(run_id, token):
                        return {'completed_days': completed, 'status': Run.Status.PAUSED}
                    phase = day.phase
                    result = _phase(run_id, token, day, phase) or {}
                    with transaction.atomic():
                        run = _owned(run_id, token)
                        day.refresh_from_db()
                        if phase == 'sources':
                            day.source_summary = result
                            run.source_summary = {**run.source_summary, 'last_day': {'date': date.isoformat(), **result}}
                            if _is_partial(result) and (result.get('status') == 'failed' or not run.config.get('allow_partial_sources', False)):
                                status = Run.Status.FAILED if result.get('status') == 'failed' else Run.Status.PARTIAL
                                day.status = status
                                day.save(update_fields=['source_summary', 'status'])
                                _save(run, source_summary=run.source_summary, status=status, error='Live daily source coverage needs review.')
                                _log(run, 'day_partial', date=date, phase=phase, summary=result)
                                return {'completed_days': completed, 'status': status}
                        elif phase in ('before_actions', 'after_actions'):
                            day.manager_summary = {**day.manager_summary, 'before' if phase == 'before_actions' else 'after': result}
                            run.manager_summary = {**run.manager_summary, 'last_day': {'date': date.isoformat(), **day.manager_summary}}
                        elif phase == 'checks':
                            day.check_summary, run.check_summary = result, result
                        day.phase = PHASES[PHASES.index(phase) + 1]
                        day.save(update_fields=['source_summary', 'manager_summary', 'check_summary', 'phase'])
                        _save(run, source_summary=run.source_summary, manager_summary=run.manager_summary, check_summary=run.check_summary,
                              lease_expires_at=timezone.now() + dt.timedelta(hours=1))
                    _log(run, 'day_phase', date=date, phase=phase, summary=result)
                with transaction.atomic():
                    run = _owned(run_id, token)
                    day.status, day.finished_at = 'complete', timezone.now()
                    day.save(update_fields=['status', 'finished_at'])
                    final = date == run.end_date
                    status = Run.Status.COMPLETE if final else (Run.Status.READY if date == run.requested_until else Run.Status.RUNNING)
                    _save(run, last_completed_date=date, status=status)
                completed += 1
                _log(run, 'day_complete', date=date)
        except Exception as exc:
            with transaction.atomic():
                run = _owned(run_id, token)
                Day.objects.filter(run=run, status='running').update(status='failed', error=str(exc)[:8000])
                _save(run, status=Run.Status.FAILED, error=str(exc)[:8000])
            _log(run, 'day_failed', error=str(exc))
            raise
    return {'completed_days': completed, 'status': Run.objects.get(pk=run_id).status}
