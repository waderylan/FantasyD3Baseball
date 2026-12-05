"""Preview/import verified historical player totals from official biography sources."""
import json
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError

from league.career_sources import collect_player_career
from league.career_storage import store_player_career
from league.player_statistics import eligible_players
from league.sources import SourceError


class Command(BaseCommand):
    help = 'Preview official completed-year player career totals; persist validated snapshots only with --apply.'

    def add_arguments(self, parser):
        parser.add_argument('--season', type=int, required=True, help='Current verified roster season.')
        parser.add_argument('--sport', choices=['baseball', 'softball', 'all'], default='all')
        parser.add_argument('--conference', action='append')
        parser.add_argument('--team', action='append', help='Exact current annual program abbreviation.')
        parser.add_argument('--player', action='append', type=int)
        parser.add_argument('--year', action='append', type=int, help='Select a historical year, such as 2025. Default: every advertised completed year.')
        parser.add_argument('--limit', type=int, help='Bound the number of selected programs.')
        parser.add_argument('--player-limit', type=int, help='Bound the number of athletes per selected program.')
        parser.add_argument('--capture-dir', required=True)
        parser.add_argument('--report', required=True)
        parser.add_argument('--refresh', action='store_true')
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--actor', help='Optional active meta commissioner username for the audit.')

    def handle(self, *args, **options):
        season = options['season']
        if not 1900 <= season <= 2200:
            raise CommandError('Roster season must be between 1900 and 2200.')
        if options['year'] and any(not 1900 <= year < season for year in options['year']):
            raise CommandError('Historical years must precede the current roster season.')
        for key in ('limit', 'player_limit'):
            if options[key] is not None and options[key] <= 0:
                raise CommandError('Source limits must be positive.')
        actor = None
        if options['actor']:
            actor = get_user_model().objects.filter(username=options['actor'], is_active=True, is_staff=True, is_superuser=True).first()
            if actor is None:
                raise CommandError('The audit actor must be an active meta commissioner.')
        players = eligible_players(season, '' if options['sport'] == 'all' else options['sport']).order_by('real_team_id', 'pk')
        if options['conference'] and options['conference'] != ['all']:
            slugs = options['conference']
            if 'all' in slugs:
                raise CommandError('Do not combine --conference all with individual conferences.')
            players = players.filter(real_team__conference_memberships__season=season,
                real_team__conference_memberships__conference__slug__in=slugs)
            found = set(players.values_list('real_team__conference_memberships__conference__slug', flat=True))
            if set(slugs) - found:
                raise CommandError('A selected conference has no verified current roster athletes.')
        if options['team']:
            players = players.filter(real_team__abbreviation__in=options['team'])
            if set(options['team']) - set(players.values_list('real_team__abbreviation', flat=True)):
                raise CommandError('A selected program has no verified current roster athletes.')
        if options['player']:
            players = players.filter(pk__in=options['player'])
            if set(options['player']) - set(players.values_list('pk', flat=True)):
                raise CommandError('A selected athlete is outside the current verified source scope.')
        report = {'schema': 1, 'season': season, 'sport': options['sport'], 'years': options['year'],
            'applied': options['apply'], 'program_limit': options['limit'], 'player_limit': options['player_limit'],
            'sources': [], 'failures': 0, 'seasons_validated': 0, 'seasons_written': 0}
        path = Path(options['report'])
        path.parent.mkdir(parents=True, exist_ok=True)
        teams, counts = set(), {}
        for player in players.distinct():
            if player.real_team_id not in teams:
                if options['limit'] and len(teams) >= options['limit']:
                    break
                teams.add(player.real_team_id)
            if options['player_limit'] and counts.get(player.real_team_id, 0) >= options['player_limit']:
                continue
            counts[player.real_team_id] = counts.get(player.real_team_id, 0) + 1
            item = {'player_id': player.pk, 'source_id': player.source_id,
                'team': player.real_team.abbreviation, 'sport': player.real_team.sport, 'season': player.season}
            try:
                packet = collect_player_career(player, capture_dir=options['capture_dir'], refresh=options['refresh'], years=options['year'])
                outcome = store_player_career(player, packet, actor=actor) if options['apply'] else {
                    'seasons_validated': len(packet['seasons']), 'seasons_written': 0}
                item.update(status='ok', **outcome, seasons=packet['seasons'], warnings=packet['warnings'])
                report['seasons_validated'] += outcome['seasons_validated']
                report['seasons_written'] += outcome['seasons_written']
                self.stdout.write(f'{player.real_team.abbreviation} {player.first_name} {player.last_name}: {outcome["seasons_validated"]} historical seasons validated.')
            except (SourceError, ValidationError, PermissionDenied) as exc:
                item.update(status='error', error=str(exc))
                report['failures'] += 1
                self.stderr.write(str(exc))
            report['sources'].append(item)
            path.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        if not report['sources']:
            raise CommandError('No verified current roster athletes were selected.')
        if report['failures']:
            raise CommandError(f'{report["failures"]} career sources need review. Existing snapshots were preserved.')
