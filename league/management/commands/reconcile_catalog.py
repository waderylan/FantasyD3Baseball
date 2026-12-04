"""Preview or apply reviewed legacy identity repairs through the meta CLI."""
import json
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError

from league.catalog_reconciliation import apply_reconciliation, build_plan
from league.sources import SourceError


class Command(BaseCommand):
    help = 'Report evidence-backed catalog identity repairs; default is read-only.'

    def add_arguments(self, parser):
        parser.add_argument('--season', type=int, required=True)
        parser.add_argument('--sport', choices=['baseball', 'softball'], required=True)
        parser.add_argument('--conference', action='append', required=True)
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument('--apply', action='store_true')
        mode.add_argument('--dry-run', action='store_true', help='Read-only preview (the default).')
        parser.add_argument('--actor', help='Active staff superuser username; required with --apply.')
        parser.add_argument('--report', help='Local JSON report path.')

    def handle(self, *args, **options):
        scope = {key: options[key] for key in ('season', 'sport')}
        scope['conferences'] = options['conference']
        try:
            plan = build_plan(**scope)
            plan['applied'] = False
            if options['apply']:
                if not options['actor']:
                    raise CommandError('--actor is required with --apply.')
                actor = get_user_model().objects.filter(username=options['actor']).first()
                if plan['conflicts'] or plan['unresolved']:
                    self._report(plan, options)
                    raise CommandError('Conflicting identities or references; no changes applied.')
                plan = apply_reconciliation(**scope, actor=actor)
                plan['applied'] = True
            self._report(plan, options)
        except (ValidationError, SourceError, OSError, IntegrityError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f'{len(plan["changes"])} reviewed changes; {len(plan["conflicts"])} conflicts; '
                          f'{len(plan["unresolved"])} unresolved duplicate groups; {len(plan["preserved"])} preserved roster omissions.')
        if plan['conflicts'] or plan['unresolved']:
            raise CommandError('Catalog identities require review; inspect the JSON report.')

    def _report(self, plan, options):
        payload = json.dumps(plan, indent=2) + '\n'
        if options['report']:
            Path(options['report']).write_text(payload, encoding='utf-8')
        else:
            self.stdout.write(payload)
