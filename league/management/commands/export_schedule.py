import json
import os

from django.core.management.base import BaseCommand, CommandError

from league.models import ScheduledGame
from league.transport import ingest_url, post_payload
from .export_stats import _parse_date


class Command(BaseCommand):
    help = 'Export source-scoped scheduled games; send only with --send.'

    def add_arguments(self, parser):
        parser.add_argument('--start-date')
        parser.add_argument('--end-date')
        parser.add_argument('--conference', help='Optional conference slug, or all for every real conference.')
        parser.add_argument('--season', type=int)
        parser.add_argument('--sport', choices=('baseball', 'softball'), default='baseball')
        parser.add_argument('--send', action='store_true')
        parser.add_argument('--url', default=os.environ.get('INGEST_URL', ''))
        parser.add_argument('--secret', default=os.environ.get('INGEST_SECRET', ''))
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        games = ScheduledGame.objects.filter(sport=options['sport']).exclude(conference__is_sample=True).select_related('conference').order_by('date', 'pk')
        if bool(options['start_date']) != bool(options['end_date']):
            raise CommandError('Pass both --start-date and --end-date.')
        if options['start_date']:
            start, end = _parse_date(options['start_date']), _parse_date(options['end_date'])
            if end < start:
                raise CommandError('End date must be on or after start date.')
            games = games.filter(date__range=(start, end))
        if options['conference'] and options['conference'] != 'all':
            games = games.filter(conference__slug=options['conference'])
        if options['season']:
            games = games.filter(date__year=options['season'])
        payload = {'sport': options['sport'], 'schedule': [
            {'source_event_id': game.source_event_id, 'conference': game.conference.slug if game.conference_id else None,
             'date': game.date.isoformat(), 'game_number': game.game_number, 'sport': game.sport,
             'away_team_name': game.away_team_name, 'home_team_name': game.home_team_name,
             'game_time': game.game_time, 'away_score': game.away_score, 'home_score': game.home_score,
             'status': game.status, 'box_score_url': game.box_score_url, 'source_url': game.source_url,
             'source_timezone': game.source_timezone, 'start_time_utc': game.start_time_utc.isoformat() if game.start_time_utc else None,
             'source_details': game.source_details}
            for game in games]}
        if not options['send']:
            self.stdout.write(json.dumps(payload, indent=2))
            return
        try:
            url = ingest_url(options['url'], '/api/ingest/schedule/')
            if options['dry_run']:
                self.stdout.write(f'[dry-run] POST {url}; Authorization: [redacted]')
                self.stdout.write(json.dumps(payload, indent=2))
                return
            result = post_payload(options['url'], options['secret'], payload, '/api/ingest/schedule/')
        except (ValueError, RuntimeError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result, indent=2))
