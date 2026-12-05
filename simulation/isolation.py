"""Fail closed before any simulation process can open an ordinary database."""
import json
import re
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

MARKER = 'simulation-instance.json'


def load_workspace(workspace, *, base_dir, database_path=None):
    base = Path(base_dir).resolve()
    workspace = Path(workspace).resolve()
    if workspace.parent != base / '.local' / 'simulations' or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,63}', workspace.name):
        raise ImproperlyConfigured('Simulation workspace must be a named directory under .local/simulations.')
    marker = workspace / MARKER
    if marker.is_symlink():
        raise ImproperlyConfigured('Simulation marker cannot be a link to another instance.')
    try:
        data = json.loads(marker.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise ImproperlyConfigured('A valid isolated simulation marker is required.') from exc
    expected = workspace / 'simulation.sqlite3'
    if (data.get('schema') != 1 or data.get('workspace') != str(workspace) or data.get('database') != str(expected)
            or data.get('name') != workspace.name or not isinstance(data.get('secret_key'), str) or len(data['secret_key']) < 40):
        raise ImproperlyConfigured('Simulation marker does not match this workspace and database.')
    if database_path is not None and Path(database_path).resolve() != expected:
        raise ImproperlyConfigured('Simulation database must be the marked isolated database.')
    if expected.is_symlink() or (expected.exists() and (expected.resolve().parent != workspace or expected.stat().st_nlink != 1)):
        raise ImproperlyConfigured('Simulation database cannot be a link to another instance.')
    return workspace, data


def require_simulation_instance():
    from django.conf import settings
    if not getattr(settings, 'SIMULATION_MODE', False):
        raise ImproperlyConfigured('This operation requires dedicated simulation settings.')
    database = settings.DATABASES['default']
    if database['ENGINE'] != 'django.db.backends.sqlite3':
        raise ImproperlyConfigured('Simulations require their own marked SQLite database.')
    workspace, _ = load_workspace(settings.SIMULATION_WORKSPACE, base_dir=settings.BASE_DIR, database_path=database['NAME'])
    return workspace


def current_run():
    require_simulation_instance()
    from simulation.models import Run
    return Run.objects.filter(instance_key=1).first()


def artifact_directory(run, *parts):
    workspace = require_simulation_instance()
    if Path(run.workspace_path).resolve() != workspace:
        raise ImproperlyConfigured('Run does not belong to this simulation workspace.')
    root = workspace / 'artifacts' / f'run-{run.pk}'
    target = root.joinpath(*parts).resolve()
    if target != root and root not in target.parents:
        raise ImproperlyConfigured('Simulation artifacts must remain inside this run directory.')
    target.mkdir(parents=True, exist_ok=True)
    return target


def instance_environment(workspace):
    from django.conf import settings
    workspace, marker = load_workspace(workspace, base_dir=settings.BASE_DIR)
    environment = os.environ.copy()
    environment.update(DJANGO_SETTINGS_MODULE='fantasy_baseball.simulation_settings',
        FANTASY_SIMULATION='1', FANTASY_SIMULATION_WORKSPACE=str(workspace),
        FANTASY_DATABASE_PATH=marker['database'], SECRET_KEY=marker['secret_key'], DEBUG='True',
        ALLOWED_HOSTS='127.0.0.1,localhost,[::1]')
    # A simulation always makes fresh public requests; a developer's replay
    # setting must not accidentally turn its execution into a cached replay.
    environment.pop('FANTASY_SOURCE_OFFLINE', None)
    return environment
