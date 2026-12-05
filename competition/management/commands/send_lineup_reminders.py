from django.core.management.base import BaseCommand, CommandError
from competition.models import League
from competition.notifications import lineup_reminders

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
    help = 'Create deduplicated in-app reminders for upcoming lineup locks. Sends no external messages.'

    def add_arguments(self, parser):
        parser.add_argument('--league', type=int)
        parser.add_argument('--hours', type=int, default=24)

    def handle(self, *args, **options):
        if not 1 <= options['hours'] <= 168:
            raise CommandError('--hours must be between 1 and 168.')
        leagues = League.objects.filter(status='active').order_by('pk')
        if options['league'] is not None:
            leagues = leagues.filter(pk=options['league'])
            if not leagues.exists():
                raise CommandError('No active league found.')
        total = 0
        for batch in _league_batches(leagues):
            for league in batch:
                try:
                    total += lineup_reminders(league, hours=options['hours'])
                except League.DoesNotExist:
                    continue  # Removed after the batch was read.
        self.stdout.write(f'Created {total} in-app lineup reminders.')
