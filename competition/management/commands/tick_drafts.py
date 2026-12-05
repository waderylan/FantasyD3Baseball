"""Run bounded draft-clock processing without a web request or hosted worker."""
import time

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from fantasy_baseball import clock as domain_clock

from competition.draft_clock import tick_draft
from competition.models import DraftClock


class Command(BaseCommand):
    help = 'Process expired draft turns once, or poll for a bounded number of iterations.'

    def add_arguments(self, parser):
        parser.add_argument('--league', action='append', type=int)
        parser.add_argument('--iterations', type=int, default=1)
        parser.add_argument('--interval', type=float, default=1)

    def handle(self, *args, **options):
        if not 1 <= options['iterations'] <= 3600 or not .1 <= options['interval'] <= 30:
            raise CommandError('Use 1-3600 iterations and an interval of 0.1-30 seconds.')
        made, failures = 0, 0
        for iteration in range(options['iterations']):
            clocks = DraftClock.objects.filter(timeout_seconds__gt=0, deadline__lte=domain_clock.now(), league__draft__status='live')
            if options['league']:
                clocks = clocks.filter(league_id__in=options['league'])
            # Finish the read before a timer transaction acquires a write lock.
            for item in list(clocks.values('league_id', 'pick_number', 'deadline')):
                try:
                    pick = tick_draft(item['league_id'], expected_pick=item['pick_number'], expected_deadline=item['deadline'])
                except ValidationError as exc:
                    failures += 1
                    self.stderr.write(f'League {item["league_id"]}: {" ".join(exc.messages)}')
                    continue
                if pick:
                    made += 1
                    self.stdout.write(f'League {item["league_id"]}: timer selected player {pick.player_id} at pick {pick.number}.')
            if iteration + 1 < options['iterations']:
                time.sleep(options['interval'])
        self.stdout.write(f'{made} timer picks; {failures} failed turns.')
        if failures:
            raise CommandError('Some expired turns could not select a legal player. Review the draft.')
