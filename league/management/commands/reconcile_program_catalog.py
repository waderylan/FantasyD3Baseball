"""Review empty external school variants before official catalog onboarding."""
import json
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.core.management.base import BaseCommand, CommandError

from league.program_onboarding import apply_program_plan, build_program_plan
from league.sources import SourceError


class Command(BaseCommand):
    help = 'Preview verified external-program adoption and archive only unreferenced duplicate placeholders.'

    def add_arguments(self, parser):
        parser.add_argument('--season', type=int, required=True)
        parser.add_argument('--sport', choices=['baseball', 'softball', 'all'], required=True)
        parser.add_argument('--conference', action='append', required=True)
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--actor')
        parser.add_argument('--report')

    def handle(self, *args, **options):
        scope = {'season': options['season'], 'sport': options['sport'], 'conferences': options['conference']}
        try:
            report = build_program_plan(**scope)
            if options['apply']:
                if not options['actor']:
                    raise CommandError('--actor is required with --apply.')
                actor = get_user_model().objects.filter(username=options['actor']).first()
                if actor is None:
                    raise CommandError('Choose an active meta commissioner actor.')
                if not report['conflicts']:
                    report = apply_program_plan(**scope, actor=actor)
            output = json.dumps(report, indent=2) + '\n'
            if options['report']:
                path = Path(options['report']); path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(output, encoding='utf-8')
            self.stdout.write(output, ending='')
            if report['conflicts']:
                raise CommandError('Program identities require reviewed source evidence; no changes applied.')
        except (SourceError, PermissionDenied) as exc:
            raise CommandError(str(exc)) from exc
