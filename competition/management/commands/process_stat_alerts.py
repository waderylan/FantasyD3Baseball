"""Bounded local processing for account-private source-statistic alerts."""
import time

from django.core.management.base import BaseCommand, CommandError

from competition.stat_feed import process_stat_alerts


class Command(BaseCommand):
    help = 'Create private alerts for newly imported followed games and saved-search matches.'

    def add_arguments(self, parser):
        parser.add_argument('--owner', type=int)
        parser.add_argument('--limit', type=int, default=25)
        parser.add_argument('--iterations', type=int, default=1)
        parser.add_argument('--interval', type=float, default=30)

    def handle(self, *args, **options):
        if not 1 <= options['limit'] <= 1000 or not 1 <= options['iterations'] <= 3600 or not 1 <= options['interval'] <= 300:
            raise CommandError('Use 1–1000 records, 1–3600 iterations, and an interval of 1–300 seconds.')
        if options['owner'] is not None and options['owner'] < 1:
            raise CommandError('Choose a positive account ID.')
        totals = {'player_alerts': 0, 'search_alerts': 0}
        for iteration in range(options['iterations']):
            result = process_stat_alerts(owner_id=options['owner'], limit=options['limit'])
            for key, value in result.items():
                totals[key] += value
            if iteration + 1 < options['iterations']:
                time.sleep(options['interval'])
        self.stdout.write(f'{totals["player_alerts"]} player alerts; {totals["search_alerts"]} saved-search alerts.')
