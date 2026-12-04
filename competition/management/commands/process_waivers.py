"""Run one league's due waiver deadline without hosted scheduling."""
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError

from competition.models import League
from competition.waivers import pending_round, process_round


class Command(BaseCommand):
    help = 'Process the due waiver deadline as the named league commissioner; safe to repeat.'

    def add_arguments(self, parser):
        parser.add_argument('--league', type=int, required=True)
        parser.add_argument('--actor', required=True, help='Active commissioner username.')

    def handle(self, *args, **options):
        try:
            league = League.objects.get(pk=options['league'])
            actor = get_user_model().objects.get(username=options['actor'], is_active=True)
            round = pending_round(league)
            if round is None:
                # Authenticate and authorize even an idempotent empty invocation.
                from competition.services import _commissioner
                from competition.waivers import _enabled
                _commissioner(league, actor)
                _enabled(league, actor)
                self.stdout.write('No pending waiver deadline.')
                return
            result = process_round(round, actor=actor)
        except (League.DoesNotExist, get_user_model().DoesNotExist, ValidationError, PermissionDenied) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f'{result["succeeded"]} claims added; {result["failed"]} claims failed.')
