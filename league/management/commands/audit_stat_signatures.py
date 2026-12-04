"""Report equal stored game payloads without treating equality as deletion proof."""
import json
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from league.stat_signatures import audit_stat_signatures


class Command(BaseCommand):
    help = 'Read-only review of identical stored statistics across same-day fixtures; findings never authorize automatic repair.'

    def add_arguments(self, parser):
        parser.add_argument('--season', type=int, required=True)
        parser.add_argument('--sport', choices=['baseball', 'softball', 'all'], required=True)
        parser.add_argument('--conference', action='append')
        parser.add_argument('--report')

    def handle(self, *args, **options):
        try:
            report = audit_stat_signatures(season=options['season'], sport=options['sport'], conferences=options['conference'])
        except ValidationError as exc:
            raise CommandError(' '.join(exc.messages)) from exc
        output = json.dumps(report, indent=2) + '\n'
        if options['report']:
            path = Path(options['report'])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(output, encoding='utf-8')
        self.stdout.write(output, ending='')
