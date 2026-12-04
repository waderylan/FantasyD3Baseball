"""Inspect private catalog reports or record a completed source review."""
import json

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError

from competition.catalog_requests import CatalogIssue, review_catalog_issue
from competition.operations import _site_admin


class Command(BaseCommand):
    help = 'List catalog data reports or resolve a report after source verification. Requires an active superuser actor.'

    def add_arguments(self, parser):
        action = parser.add_mutually_exclusive_group(required=True)
        action.add_argument('--list', action='store_true')
        action.add_argument('--resolve', metavar='ID')
        parser.add_argument('--json', action='store_true')
        parser.add_argument('--actor', required=True, help='Existing active superuser username.')
        parser.add_argument('--note', default='')

    def handle(self, *args, **options):
        actor = get_user_model().objects.filter(**{get_user_model().USERNAME_FIELD: options['actor']}).first()
        try:
            _site_admin(actor)
        except PermissionDenied as exc:
            raise CommandError('Actor must be an existing active superuser.') from exc
        if options['list']:
            if options['note']:
                raise CommandError('--note requires --resolve.')
            rows = list(CatalogIssue.objects.values('id', 'league_id', 'submitted_by_id', 'kind', 'source_url', 'message', 'status', 'resolution', 'created_at'))
            if options['json']:
                self.stdout.write(json.dumps(rows, default=str))
            else:
                for row in rows:
                    self.stdout.write(f"#{row['id']} | league {row['league_id']} | {row['kind']} | {row['status']}")
                self.stdout.write(f'{len(rows)} data issues.')
            return
        if options['json']:
            raise CommandError('--json requires --list.')
        raw = options['resolve']
        if not raw.isascii() or not raw.isdigit() or len(raw) > 18 or int(raw) < 1:
            raise CommandError('Provide a valid issue ID.')
        issue = CatalogIssue.objects.select_related('league').filter(pk=int(raw)).first()
        if issue is None:
            raise CommandError('Data issue not found.')
        try:
            review_catalog_issue(issue, actor=actor, status='resolved', note=options['note'])
        except (ValidationError, PermissionDenied) as exc:
            raise CommandError(' '.join(getattr(exc, 'messages', [str(exc)]))) from exc
        self.stdout.write(f'Data issue #{issue.pk} resolved.')
