"""Merge verified local source caches without HTTP or database writes."""
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from league.source_cache import merge_caches
from league.sources import SourceError


class Command(BaseCommand):
    help = 'Merge local source caches, keeping the newest verified response for each requested URL.'

    def add_arguments(self, parser):
        parser.add_argument('--source', action='append', required=True)
        parser.add_argument('--destination', required=True)
        parser.add_argument('--report', required=True)

    def handle(self, *args, **options):
        try:
            report = merge_caches(options['source'], options['destination'],
                                  progress=lambda phase, count, total: self.stdout.write(f'{phase}: {count}/{total}'))
            path = Path(options['report'])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        except (SourceError, OSError, ValueError, KeyError, TypeError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f'{report["verified"]} verified indexes; {report["selected_count"]} URLs selected; '
                          f'{report["skipped_count"]} indexes skipped. Report: {path}')
