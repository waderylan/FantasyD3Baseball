import datetime
import json
import os

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Exists, OuterRef, Q
from django.db.models.functions import ExtractYear

from league.api_views import HITTING_FIELDS, PITCHING_FIELDS, DECISION_FIELDS
from league.extra_statistics import HITTING_EXTRA_FIELDS, PITCHING_EXTRA_FIELDS
from league.models import ConferenceMembership, RealGame
from league.transport import ingest_url, post_payload


def _parse_date(value):
    for fmt in ('%Y-%m-%d', '%m/%d/%Y'):
        try:
            return datetime.datetime.strptime(value, fmt).date()
        except ValueError:
            pass
    raise CommandError('Dates must use YYYY-MM-DD or MM/DD/YYYY.')


def _player_log(log, fields):
    return {'player_first_name': log.player.first_name, 'player_last_name': log.player.last_name,
            'player_source_id': log.player.source_id,
            'player_team': log.player.real_team.abbreviation, 'player_season': log.player.season,
            **{field: getattr(log, field) for field in fields}}


def game_payload(game):
    return {'date': game.date.isoformat(), 'sport': game.home_team.sport, 'home_team': game.home_team.abbreviation,
            'away_team': game.away_team.abbreviation, 'game_number': game.game_number,
            'source_url': game.source_url, 'winner': game.winner.abbreviation if game.winner_id else None,
            'replace_logs': True,
            'hitting_logs': [_player_log(log, HITTING_FIELDS + HITTING_EXTRA_FIELDS) for log in game.hitting_logs.all()],
            'pitching_logs': [_player_log(log, PITCHING_FIELDS + DECISION_FIELDS + PITCHING_EXTRA_FIELDS) for log in game.pitching_logs.all()]}


class Command(BaseCommand):
    help = 'Export complete game logs, preserving every doubleheader game; send only with --send.'

    def add_arguments(self, parser):
        parser.add_argument('--start-date', required=True)
        parser.add_argument('--end-date', required=True)
        parser.add_argument('--conference', help='Optional conference slug, or all for every real conference.')
        parser.add_argument('--sport', choices=('baseball', 'softball'), default='baseball')
        parser.add_argument('--send', action='store_true')
        parser.add_argument('--url', default=os.environ.get('INGEST_URL', ''))
        parser.add_argument('--secret', default=os.environ.get('INGEST_SECRET', ''))
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        start, end = _parse_date(options['start_date']), _parse_date(options['end_date'])
        if end < start:
            raise CommandError('End date must be on or after start date.')
        games = RealGame.objects.filter(date__range=(start, end), home_team__sport=options['sport']).select_related('home_team', 'away_team', 'winner').prefetch_related(
            'hitting_logs__player__real_team', 'pitching_logs__player__real_team').order_by('date', 'game_number', 'pk')
        # Membership is evaluated for each game's year, including a date range
        # spanning realignment. Either participant can establish the boundary.
        memberships = ConferenceMembership.objects.filter(
            Q(team_id=OuterRef('home_team_id')) | Q(team_id=OuterRef('away_team_id')),
            season=ExtractYear(OuterRef('date')), sport=options['sport'],
        )
        games = games.exclude(Q(home_team__conference__is_sample=True) | Q(away_team__conference__is_sample=True))
        games = games.filter(~Exists(memberships.filter(conference__is_sample=True)))
        if options['conference'] and options['conference'] != 'all':
            games = games.filter(Exists(memberships.filter(conference__slug=options['conference'], conference__is_sample=False)))
        payload = {'sport': options['sport'], 'games': [game_payload(game) for game in games]}
        if not options['send']:
            self.stdout.write(json.dumps(payload, indent=2))
            return
        try:
            url = ingest_url(options['url'], '/api/ingest/')
            if options['dry_run']:
                self.stdout.write(f'[dry-run] POST {url}; Authorization: [redacted]')
                self.stdout.write(json.dumps(payload, indent=2))
                return
            result = post_payload(options['url'], options['secret'], payload)
        except (ValueError, RuntimeError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result, indent=2))
