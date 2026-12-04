"""Audit persisted catalog data without network access or database changes."""
import json
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from league.catalog_audit import audit_catalog


class Command(BaseCommand):
    help = 'Read-only season/sport catalog audit; print JSON and exit nonzero on invalid records.'

    def add_arguments(self, parser):
        parser.add_argument('--season', type=int, required=True)
        parser.add_argument('--sport', choices=['baseball', 'softball', 'all'], required=True)
        parser.add_argument('--conference', action='append', help='Optional conference slug; repeat to select several.')
        parser.add_argument('--report', help='Optional JSON report path; JSON is always printed to stdout.')

    def handle(self, *args, **options):
        try:
            report = audit_catalog(season=options['season'], sport=options['sport'], conferences=options['conference'])
        except ValidationError as exc:
            raise CommandError(' '.join(exc.messages)) from exc
        output = json.dumps(report, indent=2, sort_keys=True) + '\n'
        if options['report']:
            path = Path(options['report'])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(output, encoding='utf-8')
        self.stdout.write(output, ending='')
        if report['error_count']:
            raise CommandError(f'{report["error_count"]} catalog consistency errors; review the JSON report.')
