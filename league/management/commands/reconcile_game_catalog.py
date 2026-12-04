"""Repair existing fixture source identities through an audited meta command."""
import json
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError

from league.game_reconciliation import apply_game_reconciliation, build_game_plan
from league.ingestion import date_argument
from league.sources import SourceError


class Command(BaseCommand):
    help = 'Preview captured-source fixture repairs; apply requires an active staff superuser.'

    def add_arguments(self, parser):
        parser.add_argument('--season', type=int, required=True)
        parser.add_argument('--sport', choices=['baseball', 'softball'], required=True)
        parser.add_argument('--conference', action='append', required=True)
        parser.add_argument('--capture-dir', required=True, help='Verified source cache; reconciliation never downloads missing evidence.')
        parser.add_argument('--start-date')
        parser.add_argument('--end-date')
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument('--apply', action='store_true')
        mode.add_argument('--dry-run', action='store_true')
        parser.add_argument('--actor', help='Active staff superuser username; required with --apply.')
        parser.add_argument('--report')

    def handle(self, *args, **options):
        try:
            scope = {key: options[key] for key in ('season', 'sport', 'capture_dir')}
            scope.update(conferences=options['conference'],
                         start=date_argument(options['start_date']) if options['start_date'] else None,
                         end=date_argument(options['end_date']) if options['end_date'] else None)
            plan = build_game_plan(**scope)
            plan['applied'] = False
            if options['apply']:
                if not options['actor']:
                    raise CommandError('--actor is required with --apply.')
                actor = get_user_model().objects.filter(username=options['actor']).first()
                if not plan['conflicts']:
                    plan = apply_game_reconciliation(actor=actor, **scope)
                    plan['applied'] = True
            output = json.dumps(plan, indent=2) + '\n'
            if options['report']:
                Path(options['report']).write_text(output, encoding='utf-8')
            else:
                self.stdout.write(output)
            self.stdout.write(f'{len(plan["changes"])} verified fixture repairs; {len(plan["conflicts"])} blocking conflicts; '
                              f'{len(plan["pending_sources"])} pending source identities. Applied: {plan["applied"]}.')
            if plan['conflicts'] or plan['pending_sources']:
                raise CommandError('Pending or conflicting fixtures remain; independently verified repairs may have applied. Inspect the report.')
        except (ValidationError, SourceError, OSError, IntegrityError) as exc:
            raise CommandError(str(exc)) from exc
