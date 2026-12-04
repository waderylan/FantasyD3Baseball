from django.core.management.base import BaseCommand, CommandError
from competition.models import League
from competition.notifications import lineup_reminders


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
        total = sum(lineup_reminders(league, hours=options['hours']) for league in leagues.iterator())
        self.stdout.write(f'Created {total} in-app lineup reminders.')
