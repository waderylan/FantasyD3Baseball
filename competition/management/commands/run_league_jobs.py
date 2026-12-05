"""Bounded local processing for timed league actions; no external delivery."""
import time

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q
from django.utils import timezone
from fantasy_baseball import clock as domain_clock

from competition.draft_clock import tick_draft
from competition.models import DraftClock, League
from competition.notifications import lineup_reminders
from competition.waiver_models import WaiverRound
from competition.waivers import process_due_round

REMINDER_BATCH_SIZE = 100


def _league_batches(leagues):
    # Fully close each read cursor before a reminder callback can roll back.
    # A fixed upper bound keeps newly created leagues out of this pass.
    upper = leagues.order_by('-pk').values_list('pk', flat=True).first()
    last = 0
    while upper is not None:
        batch = list(leagues.filter(pk__gt=last, pk__lte=upper).order_by('pk')[:REMINDER_BATCH_SIZE])
        if not batch:
            break
        last = batch[-1].pk
        yield batch


class Command(BaseCommand):
    help = 'Process draft timers, due waivers, and in-app lineup reminders for a bounded local run.'

    def add_arguments(self, parser):
        parser.add_argument('--league', action='append', type=int)
        parser.add_argument('--iterations', type=int, default=1)
        parser.add_argument('--interval', type=float, default=1)
        parser.add_argument('--reminder-hours', type=int, default=24)

    def handle(self, *args, **options):
        if not 1 <= options['iterations'] <= 3600 or not .1 <= options['interval'] <= 30:
            raise CommandError('Use 1-3600 iterations and an interval of 0.1-30 seconds.')
        if not 1 <= options['reminder_hours'] <= 168:
            raise CommandError('Use a reminder window of 1-168 hours.')
        selected = options['league']
        if selected and League.objects.filter(pk__in=selected).count() != len(set(selected)):
            raise CommandError('A selected league does not exist.')
        totals = {'picks': 0, 'waiver_rounds': 0, 'reminders': 0, 'errors': 0}
        next_reminders = 0
        for iteration in range(options['iterations']):
            now = domain_clock.now()
            clocks = DraftClock.objects.filter(timeout_seconds__gt=0, deadline__lte=now,
                league__status='drafting', league__draft__status='live',
                league__policy__features__draft_clock=True, league__commissioner__is_active=True)
            rounds = WaiverRound.objects.filter(processed_at__isnull=True, closes_at__lte=now,
                league__status='active', league__policy__features__waivers=True,
                league__commissioner__is_active=True, league__policy__roster_locked=False)
            closed = Q(league__policy__is_demo=True) | Q(league__policy__archived_at__isnull=False) | Q(league__policy__suspended_at__isnull=False)
            clocks, rounds = clocks.exclude(closed), rounds.exclude(closed)
            if selected:
                clocks, rounds = clocks.filter(league_id__in=selected), rounds.filter(league_id__in=selected)
            for clock in list(clocks.values('league_id', 'pick_number', 'deadline')):
                try:
                    pick = tick_draft(clock['league_id'], expected_pick=clock['pick_number'],
                                      expected_deadline=clock['deadline'], now=now)
                    totals['picks'] += int(pick is not None)
                except (ValidationError, PermissionDenied) as exc:
                    totals['errors'] += 1
                    self.stderr.write(f'Draft league {clock["league_id"]}: {exc}')
            for round in list(rounds.values('pk', 'league_id')):
                try:
                    result = process_due_round(round['pk'], now=now)
                    if result and not result.get('already_processed') and not result.get('not_due') and not result.get('skipped'):
                        totals['waiver_rounds'] += 1
                except (ValidationError, PermissionDenied) as exc:
                    totals['errors'] += 1
                    self.stderr.write(f'Waiver league {round["league_id"]}: {exc}')
            # Draft clocks may tick each second. Reminders need only a minute scan.
            if time.monotonic() >= next_reminders:
                leagues = League.objects.filter(status='active', commissioner__is_active=True).exclude(
                    Q(policy__is_demo=True) | Q(policy__archived_at__isnull=False) | Q(policy__suspended_at__isnull=False)).order_by('pk')
                if selected:
                    leagues = leagues.filter(pk__in=selected)
                for batch in _league_batches(leagues):
                    for league in batch:
                        try:
                            totals['reminders'] += lineup_reminders(league, now=now, hours=options['reminder_hours'])
                        except League.DoesNotExist:
                            continue  # Removed after the batch was read.
                        except (ValidationError, PermissionDenied) as exc:
                            totals['errors'] += 1
                            self.stderr.write(f'Reminder league {league.pk}: {exc}')
                next_reminders = time.monotonic() + 60
            if iteration + 1 < options['iterations']:
                time.sleep(options['interval'])
        self.stdout.write(f'{totals["picks"]} timer picks; {totals["waiver_rounds"]} waiver rounds; '
                          f'{totals["reminders"]} in-app reminders; {totals["errors"]} errors.')
        if totals['errors']:
            raise CommandError('Some league jobs failed. Review the reported league before retrying.')
