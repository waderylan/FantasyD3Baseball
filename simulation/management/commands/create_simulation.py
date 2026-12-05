import datetime as dt
import subprocess
import sys
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from league.catalog_sources import CONFERENCES
from simulation.isolation import instance_environment
from simulation.workspaces import create_workspace, validate_config


class Command(BaseCommand):
    help = 'Create an empty marked local simulation database; no source HTTP or root data copying.'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--name', required=True)
        parser.add_argument('--season', type=int, default=2026)
        parser.add_argument('--start', type=dt.date.fromisoformat)
        parser.add_argument('--end', type=dt.date.fromisoformat)
        parser.add_argument('--conference', action='append', choices=list(CONFERENCES))
        parser.add_argument('--sport', choices=['baseball', 'softball', 'all'], default='all')
        parser.add_argument('--seed', type=int, default=1)
        parser.add_argument('--teams-per-league', type=int, default=4)
        parser.add_argument('--roster-size', type=int, default=18)
        parser.add_argument('--first-week-date', type=dt.date.fromisoformat)
        parser.add_argument('--regular-weeks', type=int, default=12)
        parser.add_argument('--allow-partial-sources', action='store_true')
        parser.add_argument('--allow-unknown-positions', action='store_true')
        parser.add_argument('--include-roster-bios', action='store_true',
            help='Fetch individual official player biographies during live roster discovery.')

    def handle(self, *args, **options):
        try:
            season = options['season']
            start, end = options['start'] or dt.date(season, 1, 1), options['end'] or dt.date(season, 12, 31)
            config = validate_config(season=season, start_date=start, end_date=end,
                conferences=options['conference'] or list(CONFERENCES),
                sports=['baseball', 'softball'] if options['sport'] == 'all' else [options['sport']],
                seed=options['seed'], teams_per_league=options['teams_per_league'],
                roster_size=options['roster_size'], allow_unknown_positions=options['allow_unknown_positions'],
                first_week_date=options['first_week_date'], regular_weeks=options['regular_weeks'],
                allow_partial_sources=options['allow_partial_sources'], include_roster_bios=options['include_roster_bios'])
            workspace = create_workspace(base_dir=settings.BASE_DIR, name=options['name'], season=season,
                start_date=start, end_date=end, config=config)
            environment = instance_environment(workspace)
            for command in (['migrate', '--noinput'], ['initialize_simulation']):
                result = subprocess.run([sys.executable, str(Path(settings.BASE_DIR) / 'manage.py'), *command,
                    '--settings=fantasy_baseball.simulation_settings'], cwd=settings.BASE_DIR, env=environment,
                    capture_output=True, text=True, check=False)
                with (workspace / 'creation.log').open('a', encoding='utf-8') as log:
                    log.write(result.stdout + result.stderr)
                if result.returncode:
                    raise CommandError(f'Isolated setup failed; preserved evidence at {workspace / "creation.log"}.')
        except (OSError, ValueError, ValidationError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f'Created isolated simulation: {workspace}\nDatabase: {workspace / "simulation.sqlite3"}\n'
                          'Live roster discovery starts only after bootstrap is queued.')
