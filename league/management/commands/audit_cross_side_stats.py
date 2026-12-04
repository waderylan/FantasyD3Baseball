"""Report opposing totals and source evidence without changing catalog data."""
import json
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from league.cross_side_audit import audit_cross_side_stats


class Command(BaseCommand):
    help = 'Read-only opposing R/H/BB/SO/HR review; publication conflicts are nonfatal findings, never automatic corrections.'

    def add_arguments(self, parser):
        parser.add_argument('--season', type=int, required=True)
        parser.add_argument('--sport', choices=['baseball', 'softball', 'all'], required=True)
        parser.add_argument('--conference', action='append')
        parser.add_argument('--limit', type=int, help='Optional positive maximum games, ordered by date and ID; reports truncation.')
        parser.add_argument('--report')

    def handle(self, *args, **options):
        try:
            report = audit_cross_side_stats(season=options['season'], sport=options['sport'],
                conferences=options['conference'], limit=options['limit'])
        except ValidationError as exc:
            raise CommandError(' '.join(exc.messages)) from exc
        output = json.dumps(report, indent=2) + '\n'
        if options['report']:
            path = Path(options['report'])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(output, encoding='utf-8')
        self.stdout.write(output, ending='')
