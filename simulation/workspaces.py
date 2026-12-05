"""Create fresh local simulation instances without copying source or user data."""
import datetime as dt
import json
import re
import secrets
from pathlib import Path

from django.core.exceptions import ValidationError
from django.utils import timezone

from league.catalog_sources import CONFERENCES
from simulation.isolation import MARKER, load_workspace, require_simulation_instance


def validate_config(*, season, start_date, end_date, conferences, sports, seed=1,
                    teams_per_league=4, roster_size=18, allow_partial_sources=False,
                    allow_unknown_positions=False, first_week_date=None, regular_weeks=12,
                    include_roster_bios=False):
    if type(season) is not int or not 2020 <= season <= 2100:
        raise ValidationError('Season must be between 2020 and 2100.')
    if (type(start_date) is not dt.date or type(end_date) is not dt.date or start_date.year != season
            or end_date.year != season or start_date > end_date):
        raise ValidationError('Simulation dates must be an ordered window within the selected season.')
    if (not isinstance(conferences, list) or not conferences or any(not isinstance(value, str) for value in conferences)
            or len(set(conferences)) != len(conferences) or any(value not in CONFERENCES for value in conferences)):
        raise ValidationError('Select one or more configured conferences without duplicates.')
    if (not isinstance(sports, list) or not sports or any(not isinstance(value, str) for value in sports)
            or len(set(sports)) != len(sports) or any(value not in ('baseball', 'softball') for value in sports)):
        raise ValidationError('Select baseball, softball, or both without duplicates.')
    if type(seed) is not int or not 0 <= seed <= 2**31 - 1:
        raise ValidationError('Seed must be an integer between 0 and 2147483647.')
    if type(teams_per_league) is not int or not 2 <= teams_per_league <= 12:
        raise ValidationError('Use 2-12 managers per league.')
    if type(roster_size) is not int or not 1 <= roster_size <= 18:
        raise ValidationError('Use 1-18 players per team.')
    if type(regular_weeks) is not int or not 1 <= regular_weeks <= 40:
        raise ValidationError('Use 1-40 regular weeks.')
    first_week_date = first_week_date or start_date + dt.timedelta(days=(7 - start_date.weekday()) % 7 or 7)
    if (type(first_week_date) is not dt.date or first_week_date <= start_date
            or first_week_date.weekday() != 0 or first_week_date.year != season):
        raise ValidationError('First fantasy week must begin on a Monday after the simulation start within the selected year.')
    if (first_week_date + dt.timedelta(weeks=regular_weeks, days=-1)).year != season:
        raise ValidationError('The final regular week must end within the selected season.')
    if any(type(flag) is not bool for flag in (allow_partial_sources, allow_unknown_positions, include_roster_bios)):
        raise ValidationError('Source options require explicit boolean flags.')
    return {'conferences': conferences, 'sports': sports, 'seed': seed, 'teams_per_league': teams_per_league,
            'roster_size': roster_size, 'allow_partial_sources': allow_partial_sources,
            'allow_unknown_positions': allow_unknown_positions, 'first_week_date': first_week_date.isoformat(),
            'regular_weeks': regular_weeks, 'include_roster_bios': include_roster_bios}


def create_workspace(*, base_dir, name, season, start_date, end_date, config):
    if not isinstance(name, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,63}', name):
        raise ValidationError('Simulation name must contain 1-64 lowercase letters, digits, or hyphens.')
    config = validate_config(season=season, start_date=start_date, end_date=end_date,
        **{**config, 'first_week_date': dt.date.fromisoformat(config['first_week_date']) if config.get('first_week_date') else None})
    base = Path(base_dir).resolve()
    parent = base / '.local' / 'simulations'
    if parent.resolve() != parent:
        raise ValidationError('Simulation directory cannot redirect outside this project.')
    workspace = parent / name
    workspace.mkdir(parents=True, exist_ok=False)
    database = workspace / 'simulation.sqlite3'
    with database.open('xb'):
        pass
    marker = {'schema': 1, 'name': name, 'workspace': str(workspace), 'database': str(database),
              'secret_key': secrets.token_urlsafe(64), 'created_at': timezone.now().isoformat(),
              'season': season, 'start_date': start_date.isoformat(), 'end_date': end_date.isoformat(), 'config': config}
    with (workspace / MARKER).open('x', encoding='utf-8') as stream:
        json.dump(marker, stream, indent=2)
        stream.write('\n')
    try:
        (workspace / MARKER).chmod(0o600)
    except OSError:
        pass
    load_workspace(workspace, base_dir=base, database_path=database)
    return workspace


def initialize_run():
    from django.conf import settings
    from django.db import transaction
    from simulation.models import Run
    workspace = require_simulation_instance()
    _, marker = load_workspace(workspace, base_dir=settings.BASE_DIR, database_path=settings.DATABASES['default']['NAME'])
    start, end = dt.date.fromisoformat(marker['start_date']), dt.date.fromisoformat(marker['end_date'])
    config = validate_config(season=marker['season'], start_date=start, end_date=end,
        **{**marker['config'], 'first_week_date': dt.date.fromisoformat(marker['config']['first_week_date'])})
    with transaction.atomic():
        if Run.objects.exists():
            raise ValidationError('A run already exists in this workspace.')
        return Run.objects.create(name=marker['name'], season=marker['season'], start_date=start, end_date=end,
            current_at=timezone.make_aware(dt.datetime.combine(start, dt.time.min)), workspace_path=str(workspace), config=config)
