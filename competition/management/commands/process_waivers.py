"""Run one league's due waiver deadline without hosted scheduling."""
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from fantasy_baseball import clock as domain_clock

from competition.models import League
from competition.waivers import pending_round, process_round, process_due_round
from competition.waiver_models import WaiverRound


class Command(BaseCommand):
    help = 'Process the due waiver deadline as the named league commissioner; safe to repeat.'

    def add_arguments(self, parser):
        parser.add_argument('--league', type=int)
        parser.add_argument('--actor', help='Active commissioner username for a manual league run.')
        parser.add_argument('--due-all', action='store_true', help='Process due deadlines as the system, without impersonating a manager.')
        parser.add_argument('--limit', type=int, default=100, help='Maximum deadlines for a system run (1–1000).')

    def handle(self, *args, **options):
        if options['due_all']:
            if options['league'] or options['actor'] or not 1 <= options['limit'] <= 1000:
                raise CommandError('Use --due-all with an optional --limit from 1 to 1000.')
            now = domain_clock.now()
            ids = list(WaiverRound.objects.filter(processed_at__isnull=True, closes_at__lte=now).order_by('closes_at', 'pk').values_list('pk', flat=True)[:options['limit']])
            failures = 0
            for round_id in ids:
                try:
                    result = process_due_round(round_id, now=now)
                    self.stdout.write(f'Deadline {round_id}: {result}')
                except (ValidationError, PermissionDenied, WaiverRound.DoesNotExist) as exc:
                    self.stderr.write(f'Deadline {round_id}: {exc}')
                    failures += 1
            if failures:
                raise CommandError(f'{failures} deadlines remain paused or invalid.')
            return
        if not options['league'] or not options['actor']:
            raise CommandError('Use --league and --actor for a manual run, or --due-all for the system processor.')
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
