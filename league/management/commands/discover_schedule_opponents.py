import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from league.opponent_discovery import discover_schedule_opponents
from league.sources import SourceError


class Command(BaseCommand):
    help = 'Read official annual school schedules and conference calendars; report opponent candidates without database changes.'

    def add_arguments(self, parser):
        parser.add_argument('--season', type=int, required=True)
        parser.add_argument('--sport', choices=['all', 'baseball', 'softball'], default='all')
        parser.add_argument('--conference', action='append')
        parser.add_argument('--team', type=int, action='append')
        parser.add_argument('--limit', type=int)
        parser.add_argument('--workers', type=int, default=4)
        parser.add_argument('--capture-dir', default='.local/schedule-opponent-captures')
        parser.add_argument('--report', required=True)
        parser.add_argument('--offline', action='store_true')
        parser.add_argument('--refresh', action='store_true')
        parser.add_argument('--schools-only', action='store_true')

    def handle(self, *args, **options):
        try:
            report = discover_schedule_opponents(season=options['season'], sport=options['sport'],
                conferences=options['conference'], team_ids=options['team'], limit=options['limit'], workers=options['workers'],
                capture_dir=options['capture_dir'], offline=options['offline'], refresh=options['refresh'],
                include_conferences=not options['schools_only'])
            path = Path(options['report'])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(report, indent=2, sort_keys=True) + '\n', encoding='utf-8')
        except (SourceError, OSError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f'{report["selected_programs"]}/{report["requested_programs"]} programs; sources {report["summary"]["sources"]}; candidate groups {report["summary"]["candidates"]}; report {path}')
