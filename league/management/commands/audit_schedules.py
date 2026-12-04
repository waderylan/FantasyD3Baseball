"""Rerun source calendar and official school comparisons from verified captures."""
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from league.schedule_audit import audit_schedules
from league.sources import SourceError


class Command(BaseCommand):
    help = 'Audit captured conference calendars and school schedules offline; no database changes or network requests.'

    def add_arguments(self, parser):
        parser.add_argument('--season', type=int, required=True)
        parser.add_argument('--sport', choices=['all', 'baseball', 'softball'], required=True)
        parser.add_argument('--conference', action='append')
        parser.add_argument('--manifest', default=str(Path(__file__).resolve().parents[2] / 'source_fixtures' / 'game_coverage2026' / 'manifest.json'))
        parser.add_argument('--report')
        parser.add_argument('--capture-dir', action='append', help='Read cached official school schedules from this directory; repeat for several workers. No downloads.')

    def handle(self, *args, **options):
        try:
            report = audit_schedules(manifest_path=options['manifest'], season=options['season'], sport=options['sport'], conferences=options['conference'], capture_dirs=options['capture_dir'])
        except (SourceError, OSError, KeyError, TypeError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        output = json.dumps(report, indent=2, sort_keys=True) + '\n'
        if options['report']:
            path = Path(options['report'])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(output, encoding='utf-8')
        self.stdout.write(output, ending='')
        if report['failures']:
            raise CommandError(f'{report["failures"]} captured schedule source records need review.')
