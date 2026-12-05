"""Live roster-first and day-scoped ingestion for an isolated simulation.

Only ordinary source discovery/parsers/import commands create catalog data.
Captures are output evidence. They are never inputs for a resumed HTTP stage.
"""
import datetime as dt
import hashlib
import io
import json
import os
import subprocess
import uuid
from contextlib import contextmanager
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection, transaction

from fantasy_baseball import clock
from league.catalog_discovery import apply_discovery, discover_conference
from league.catalog_sources import CONFERENCES
from league.models import Conference, HittingGameLog, PitchingGameLog, RealGame, ScheduledGame
from league.source_session import live_sources
from league.sources import SourceError
from simulation.isolation import artifact_directory, require_simulation_instance
from simulation.models import Run

ROSTER_DISCOVERY_POLICY = 3


def _json_bytes(value):
    return (json.dumps(value, cls=DjangoJSONEncoder, indent=2, sort_keys=True) + '\n').encode('utf-8')


def _io_path(path):
    path = Path(path).absolute()
    value = str(path)
    if os.name == 'nt' and not value.startswith('\\\\?\\'):
        value = '\\\\?\\UNC\\' + value[2:] if value.startswith('\\\\') else '\\\\?\\' + value
    return Path(value)


def _write(path, value):
    path = _io_path(path)
    temporary = path.with_name('.' + uuid.uuid4().hex + '.tmp')
    temporary.write_bytes(_json_bytes(value))
    os.replace(temporary, path)


def _sha(path):
    return hashlib.sha256(_io_path(path).read_bytes()).hexdigest()


def _revision():
    result = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=settings.BASE_DIR,
                            capture_output=True, text=True, check=False)
    return result.stdout.strip() if result.returncode == 0 else 'unknown'


def _guard(run):
    require_simulation_instance()
    if connection.in_atomic_block:
        raise SourceError('Live source ingestion must run outside database transactions.')
    run = Run.objects.get(pk=run.pk)
    root = artifact_directory(run, 'sources')
    return run, root


def _scope(run):
    slugs = run.config.get('conferences') or ['all']
    slugs = [slugs] if isinstance(slugs, str) else slugs
    sports = run.config.get('sports') or ['baseball', 'softball']
    sports = [sports] if isinstance(sports, str) else sports
    if not isinstance(slugs, list) or not slugs or any(not isinstance(slug, str) for slug in slugs):
        raise SourceError('Simulation conferences must be configured official slugs.')
    if 'all' in slugs:
        if slugs != ['all']:
            raise SourceError('Conference all cannot be combined with individual slugs.')
        slugs = list(CONFERENCES)
    if set(slugs) - set(CONFERENCES) or len(slugs) != len(set(slugs)):
        raise SourceError('Simulation conference scope contains unknown or duplicate slugs.')
    if sports == ['all']:
        sports = ['baseball', 'softball']
    if (not isinstance(sports, list) or not sports or any(not isinstance(sport, str) or sport not in {'baseball', 'softball'} for sport in sports)
            or len(sports) != len(set(sports))):
        raise SourceError('Simulation sports must be baseball and/or softball.')
    if not 1900 <= run.season <= 2200 or run.start_date.year != run.season or run.end_date.year != run.season:
        raise SourceError('Simulation dates must remain within the requested season.')
    if any(not isinstance(run.config.get(flag, False), bool) for flag in ('allow_partial_sources', 'allow_unknown_positions', 'include_roster_bios')):
        raise SourceError('Source options require explicit boolean configuration.')
    scope = {'season': run.season, 'start_date': run.start_date.isoformat(), 'end_date': run.end_date.isoformat(),
            'conferences': slugs, 'sports': sports,
            'allow_partial_sources': bool(run.config.get('allow_partial_sources', False)),
            'allow_unknown_positions': bool(run.config.get('allow_unknown_positions', False))}
    # Omit the default so completed v1/v2 scope identities remain readable.
    if run.config.get('include_roster_bios', False):
        scope['include_roster_bios'] = True
    return scope


@contextmanager
def _source_lock(root):
    """A dead worker releases this OS lock; no stale database lease is retained."""
    stream = (root / 'worker.lock').open('a+b')
    stream.seek(0, os.SEEK_END)
    if stream.tell() == 0:
        stream.write(b'0')
        stream.flush()
    stream.seek(0)
    acquired = False
    try:
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        acquired = True
        yield
    except (BlockingIOError, PermissionError) as exc:
        if not acquired:
            raise SourceError('Another source worker owns this simulation run.') from exc
        raise
    finally:
        if acquired:
            stream.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        stream.close()


def _checkpoint(root, name, scope):
    directory = root / name
    directory.mkdir(parents=True, exist_ok=True)
    pointer = directory / 'latest.json'
    if not pointer.exists():
        return directory, None
    reference = json.loads(pointer.read_text(encoding='utf-8'))
    path = Path(reference['report_path']).resolve()
    if directory.resolve() not in path.parents or not path.is_file() or _sha(path) != reference['report_sha256']:
        raise SourceError('Source checkpoint path or checksum is invalid.')
    previous = json.loads(path.read_text(encoding='utf-8'))
    previous_identity = {key: value for key, value in previous['scope'].items() if key != 'allow_partial_sources'}
    current_identity = {key: value for key, value in scope.items() if key != 'allow_partial_sources'}
    if previous_identity != current_identity:
        raise SourceError('Source scope changed after checkpoint creation; create a separate run.')
    if previous['scope'].get('allow_partial_sources') and not scope['allow_partial_sources']:
        raise SourceError('Partial source approval cannot be revoked after source checkpoints exist.')
    return directory, {**previous, **reference}


def _progress(root, name, status, *, request_count=0, programs_ready=None):
    """Display-only telemetry; a missing file never changes source decisions."""
    value = {'current_stage': name, 'status': status,
             'updated_at': dt.datetime.now(dt.timezone.utc).isoformat(),
             'request_count': request_count}
    if programs_ready is not None:
        value['programs_ready'] = programs_ready
    try:
        _write(root / 'progress.json', value)
    except OSError:
        # Reports and checkpoints remain authoritative if telemetry is unwritable.
        pass


def _stage(root, name, scope, operation, *, retry_failed=False):
    _progress(root, name, 'running')
    try:
        return _execute_stage(root, name, scope, operation, retry_failed=retry_failed)
    except Exception:
        _progress(root, name, 'failed')
        raise


def _execute_stage(root, name, scope, operation, *, retry_failed=False):
    directory, previous = _checkpoint(root, name, scope)
    approval = previous and not previous['scope'].get('allow_partial_sources') and scope['allow_partial_sources']
    if previous and (previous['status'] == 'ok' or not retry_failed or
                     approval and previous['status'] == 'partial' and name.startswith('discover-')):
        _progress(root, name, 'resumed', request_count=previous.get('request_count', 0),
                  programs_ready=previous.get('counts', {}).get('programs_ready'))
        return {**previous, 'resumed': True}
    attempt = max([int(path.name.split('-')[1]) for path in directory.glob('attempt-*')
                   if path.is_dir() and path.name.split('-')[1].isdigit()], default=0) + 1
    output = directory / f'attempt-{attempt:04d}'
    output.mkdir()
    # Keep the 95-character digest metadata filenames out of the readable
    # stage/attempt tree. Windows otherwise hits MAX_PATH in normal worktrees.
    capture_path = (root / 'c' / hashlib.sha256(name.encode()).hexdigest()[:16] / str(attempt)).resolve()
    if root.resolve() not in capture_path.parents:
        raise SourceError('Source capture directory escapes the simulation artifacts.')
    captures = _io_path(capture_path)
    captures.mkdir(parents=True)
    journal = output / 'requests.jsonl'
    request_count = 0
    source_attempt_count = 0

    def observe(event):
        nonlocal request_count, source_attempt_count
        source_attempt_count += 1
        request_count += bool(event['http_attempted'])
        with journal.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(event, cls=DjangoJSONEncoder, sort_keys=True) + '\n')
            stream.flush()
            os.fsync(stream.fileno())
        _progress(root, name, 'running', request_count=request_count)

    outcome = {'stage': name, 'attempt': attempt, 'scope': scope, 'code_revision': _revision(),
               'capture_directory': str(captures),
               'started_at': dt.datetime.now(dt.timezone.utc).isoformat(), 'resumed': False}
    try:
        with live_sources(observe, capture_dir=captures):
            outcome.update(operation(output, captures))
    except Exception as exc:
        outcome.update(status='partial' if isinstance(exc, (SourceError, CommandError)) else 'failed',
                       errors=[{'kind': 'source' if isinstance(exc, (SourceError, CommandError))
                                                 else 'application', 'type': type(exc).__name__, 'message': str(exc)}])
    outcome.update(finished_at=dt.datetime.now(dt.timezone.utc).isoformat(), request_count=request_count,
                   source_attempt_count=source_attempt_count,
                   requests_path=str(journal), requests_sha256=_sha(journal) if journal.exists() else None)
    path = output / 'outcome.json'
    _write(path, outcome)
    reference = {'report_path': str(path), 'report_sha256': _sha(path)}
    _write(directory / 'latest.json', reference)
    _progress(root, name, outcome['status'], request_count=request_count,
              programs_ready=outcome.get('counts', {}).get('programs_ready'))
    return {**outcome, **reference}


def _invariants(*, date=None):
    filters = {'date__gt': date} if date else {}
    return {'scheduled_games': ScheduledGame.objects.filter(**filters).count(),
            'real_games': RealGame.objects.filter(**filters).count(),
            'hitting_logs': HittingGameLog.objects.filter(**({'game__date__gt': date} if date else {})).count(),
            'pitching_logs': PitchingGameLog.objects.filter(**({'game__date__gt': date} if date else {})).count()}


def _summary(root, name, run, scope, steps, *, date=None, invariants=None, discovery_policy=None):
    errors = [{**error, 'stage': step['stage']} for step in steps for error in step.get('errors', [])]
    status = 'failed' if any(step['status'] == 'failed' for step in steps) else 'partial' if errors or any(
        step['status'] == 'partial' for step in steps) else 'ok'
    if invariants and any(invariants.values()):
        status = 'failed'
        errors.append({'kind': 'invariant', 'message': 'Game data exists beyond the allowed source date.',
                       'counts': invariants})
    counts = {}
    for step in steps:
        for key, value in step.get('counts', {}).items():
            counts[key] = counts.get(key, 0) + value
    payload = {'schema': 1, 'run_id': run.pk, 'source_date': date.isoformat() if date else None,
               'domain_as_of': run.current_at.isoformat(), 'scope': scope, 'status': status,
               'steps': [{key: value for key, value in step.items() if key != 'data'} for step in steps],
               'counts': counts, 'errors': errors, 'invariants': invariants,
               'request_count': sum(step.get('request_count', 0) for step in steps),
               'fresh_request_count': sum(step.get('request_count', 0) for step in steps if not step.get('resumed')),
               'historical_limit': 'Live endpoints expose current revisions of historical sources; original publication delays and roster changes are unknown.'}
    if discovery_policy is not None:
        payload['roster_discovery_policy'] = discovery_policy
    summaries = root / 'summaries'
    summaries.mkdir(exist_ok=True)
    path = summaries / (Path(name).stem + '-' + uuid.uuid4().hex + '.json')
    _write(path, payload)
    reference = {'report_path': str(path), 'report_sha256': _sha(path)}
    _write(root / name, reference)
    return {**payload, **reference}


def _discovery_operation(run, conference, sport, scope):
    def execute(output, captures):
        report = discover_conference(conference, season=run.season, sport=sport, capture_dir=captures,
            refresh=True, prefer_registry_metadata=True,
            allow_unknown_positions=scope['allow_unknown_positions'], include_played_identities=True,
            include_profiles=True, include_profile_bios=scope.get('include_roster_bios', False))
        _write(output / 'discovery.json', report)
        errors = [{'kind': 'source', 'program': member['label'], 'message': member.get('error', 'Roster is unresolved.')}
                  for member in report['members'] if member['status'] != 'ready']
        errors.extend({'kind': 'source', 'category': 'completeness_limitation', 'program': item['program'],
                       'message': item['reason']} for item in report.get('completeness_limitations', []))
        return {'status': 'partial' if errors else 'ok', 'data': report, 'errors': errors,
                'warnings': [{'program': member['label'], 'details': warning}
                    for member in report['members'] for warning in member.get('roster', {}).get('profile_warnings', [])],
                'counts': {'programs_discovered': len(report['members']), 'programs_ready': sum(
                    member['status'] == 'ready' for member in report['members'])}}
    return execute


def _apply_operation(discoveries, *, partial):
    def execute(output, captures):
        counts = {'programs_applied': 0, 'players_validated': 0, 'unknown_positions': 0, 'photo_urls': 0,
                  'player_profiles': 0}
        errors = []
        # No HTTP is called during these short catalog transactions.
        for stage in discoveries:
            report = stage['data']
            conference = Conference.objects.get(slug=report['conference'])
            for member in report['members']:
                if member['status'] != 'ready':
                    continue
                one = {**report, 'members': [member], 'failures': 0, 'removed_team_ids': []}
                try:
                    apply_discovery(conference, one)
                except Exception as exc:
                    if not partial or not isinstance(exc, SourceError):
                        raise
                    errors.append({'kind': 'source', 'program': member['label'], 'message': str(exc)})
                    continue
                counts['programs_applied'] += 1
                records = member['roster']['records']
                counts['players_validated'] += len(records)
                counts['unknown_positions'] += sum(record['position'] == 'UNK' for record in records)
                counts['photo_urls'] += sum(bool(record.get('photo_url')) for record in records)
                counts['player_profiles'] += sum(bool(record.get('profile', {}).get('source_fields')) for record in records)
        if not counts['programs_applied']:
            return {'status': 'failed', 'errors': [*errors, {'kind': 'source',
                    'message': 'No independently validated program roster could be applied.'}], 'counts': counts}
        return {'status': 'partial' if errors else 'ok', 'errors': errors, 'counts': counts}
    if partial:
        return execute
    def atomic_execute(output, captures):
        with transaction.atomic():
            return execute(output, captures)
    return atomic_execute


def bootstrap_sources(run):
    """Discover live rosters before fantasy setup; never create game rows."""
    run, root = _guard(run)
    scope = _scope(run)
    with _source_lock(root):
        for policy, apply_name, discovery_prefix in ((ROSTER_DISCOVERY_POLICY, 'bootstrap-apply-v3', 'discover-v3'),
                                                     (2, 'bootstrap-apply-v2', 'discover-v2'),
                                                     (1, 'bootstrap-apply', 'discover')):
            _, existing = _checkpoint(root, apply_name, scope)
            if existing and (existing['status'] == 'ok' or scope['allow_partial_sources'] and existing['status'] == 'partial'):
                discovery_steps = [_checkpoint(root, f'{discovery_prefix}-{slug}-{sport}', scope)[1]
                                   for slug in scope['conferences'] for sport in scope['sports']]
                if any(stage is None for stage in discovery_steps):
                    raise SourceError('Bootstrap checkpoint is missing a discovery stage.')
                return _summary(root, 'bootstrap.json', run, scope, [*discovery_steps, existing], discovery_policy=policy)
        if any(_invariants().values()):
            raise SourceError('Source bootstrap requires an empty game catalog; no season logs may be preloaded.')
        from competition.models import League
        if League.objects.exists():
            raise SourceError('Live roster discovery must complete before fantasy leagues are created.')
        call_command('setup_catalog', season=run.season, sport='all', conference=scope['conferences'],
                     sources_only=True, stdout=io.StringIO())
        discoveries = []
        for slug in scope['conferences']:
            conference = Conference.objects.get(slug=slug)
            for sport in scope['sports']:
                discoveries.append(_stage(root, f'discover-v3-{slug}-{sport}', scope,
                    _discovery_operation(run, conference, sport, scope), retry_failed=True))
        # Strict discovery remains all-or-none across the entire requested scope.
        if any(stage['status'] == 'failed' for stage in discoveries) or (
                not scope['allow_partial_sources'] and any(stage['status'] != 'ok' for stage in discoveries)):
            return _summary(root, 'bootstrap.json', run, scope, discoveries, invariants=_invariants(),
                            discovery_policy=ROSTER_DISCOVERY_POLICY)
        ready = [stage for stage in discoveries if 'data' in stage]
        applied = _stage(root, 'bootstrap-apply-v3', scope,
                         _apply_operation(ready, partial=scope['allow_partial_sources']), retry_failed=True)
        return _summary(root, 'bootstrap.json', run, scope, [*discoveries, applied], invariants=_invariants(),
                        discovery_policy=ROSTER_DISCOVERY_POLICY)


def _command_operation(kind, run, slug, sport, date):
    def execute(output, captures):
        report_path = output / 'command.json'
        stdout, stderr = io.StringIO(), io.StringIO()
        command_error = None
        try:
            call_command(kind, season=run.season, sport=sport, conference=[slug],
                         start_date=date.isoformat(), end_date=date.isoformat(), refresh=True,
                         capture_dir=str(captures), report=str(report_path), stdout=stdout, stderr=stderr)
        except CommandError as exc:
            command_error = str(exc)
        finally:
            (output / 'stdout.txt').write_text(stdout.getvalue(), encoding='utf-8')
            (output / 'stderr.txt').write_text(stderr.getvalue(), encoding='utf-8')
        if not report_path.exists():
            raise SourceError(command_error or 'Source command returned without its report.')
        report = json.loads(report_path.read_text(encoding='utf-8'))
        errors = []
        counts = {}
        if kind == 'scrape_schedule':
            for source in report.get('sources', []):
                counts['schedule_events_validated'] = counts.get('schedule_events_validated', 0) + source.get('validated_games', 0)
                counts['schedule_quarantines'] = counts.get('schedule_quarantines', 0) + len(source.get('source_errors', []))
                errors.extend({'kind': 'source', **error} for error in source.get('source_errors', []))
                if source.get('error'):
                    errors.append({'kind': 'source', 'message': source['error']})
        else:
            rows = report.get('games', [])
            counts = {'boxscores_attempted': len(rows), 'boxscores_parsed': sum(bool(row.get('parsed')) for row in rows),
                      'boxscores_identity_validated': sum(bool(row.get('identity_validated')) for row in rows),
                      'games_persisted': sum(row['status'] == 'ok' and not row.get('skipped') for row in rows),
                      'games_skipped': sum(row.get('skipped', 0) for row in rows if row['status'] == 'ok'),
                      'stat_lines_written': sum(row.get('lines', 0) for row in rows if row['status'] == 'ok')}
            errors.extend({'kind': 'source', **row} for row in rows if row['status'] == 'error')
            for discovery in report.get('discovery', []):
                errors.extend({'kind': 'source', **error} for error in discovery.get('source_errors', []))
                if discovery.get('error'):
                    errors.append({'kind': 'source', 'message': discovery['error']})
        if command_error and not errors:
            errors.append({'kind': 'source', 'message': command_error})
        return {'status': 'partial' if errors or report.get('failures') else 'ok', 'errors': errors,
                'counts': counts, 'command': kind, 'command_report': str(report_path),
                'command_report_sha256': _sha(report_path)}
    return execute


def ingest_source_day(run, date, retry_failed=False):
    """Refresh the selected day's real schedules and their discovered boxes."""
    run, root = _guard(run)
    scope = _scope(run)
    if isinstance(date, dt.datetime) or not isinstance(date, dt.date):
        raise SourceError('Source date must be a calendar date.')
    if not run.start_date <= date <= run.end_date or date != clock.localdate(run.current_at):
        raise SourceError('Source date must match the controller day within the run window.')
    if run.last_completed_date and date < run.last_completed_date:
        raise SourceError('Source ingestion cannot move backwards through completed days.')
    with _source_lock(root):
        bootstrap = None
        for policy, stage_name in ((3, 'bootstrap-apply-v3'), (2, 'bootstrap-apply-v2'), (1, 'bootstrap-apply')):
            _, bootstrap = _checkpoint(root, stage_name, scope)
            if bootstrap is not None:
                break
        if not bootstrap or not (bootstrap['status'] == 'ok' or scope['allow_partial_sources'] and bootstrap['status'] == 'partial'):
            raise SourceError('Live roster bootstrap must finish before daily game discovery.')
        initial = _invariants(date=date)
        if any(initial.values()):
            raise SourceError('Future game data is already present in the isolated simulation.')
        steps = []
        aborted = False
        for slug in scope['conferences']:
            for sport in scope['sports']:
                for kind in ('scrape_schedule', 'scrape_stats'):
                    stage = _stage(root, f'{date.isoformat()}-{kind}-{slug}-{sport}', scope,
                        _command_operation(kind, run, slug, sport, date), retry_failed=retry_failed)
                    steps.append(stage)
                    if stage['status'] == 'failed':
                        aborted = True
                        break
                if aborted:
                    break
            if aborted:
                break
        return _summary(root, f'{date.isoformat()}.json', run, scope, steps, date=date,
                        invariants=_invariants(date=date), discovery_policy=policy)
