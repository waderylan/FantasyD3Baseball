"""Refresh optional public athlete details without replacing player identities."""
import json
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import F

from league.ingestion import selected_conferences
from league.models import Player, PlayerProfile, RealTeam
from league.player_profiles import PROFILE_FIELDS, ProfileSeasonMismatch, enrich_roster_profiles
from league.profile_storage import validate_player_profile
from league.sources import SourceError, fetch_source, school_source_hosts


class Command(BaseCommand):
    help = 'Preview season-verified roster heights, weights, hometowns, positions and biographies; write with --apply.'

    def add_arguments(self, parser):
        parser.add_argument('--season', required=True, type=int)
        parser.add_argument('--sport', choices=['baseball', 'softball', 'all'], default='all')
        parser.add_argument('--conference', action='append')
        parser.add_argument('--team', action='append', help='Exact program abbreviation; repeat to select programs.')
        parser.add_argument('--player', action='append', type=int, help='Existing player ID; repeat to select athletes.')
        parser.add_argument('--limit', type=int, help='Maximum number of selected programs.')
        parser.add_argument('--player-limit', type=int, help='Maximum athletes per selected program, ordered by ID.')
        parser.add_argument('--include-bios', action='store_true', help='Fetch individual biographies after roster details.')
        parser.add_argument('--bio-limit', type=int, help='Maximum individual biography requests per program; roster list details remain complete.')
        parser.add_argument('--capture-dir')
        parser.add_argument('--report', required=True)
        parser.add_argument('--refresh', action='store_true')
        parser.add_argument('--apply', action='store_true')

    def handle(self, *args, **options):
        season = options['season']
        if not 1900 <= season <= 2200:
            raise CommandError('Season must be between 1900 and 2200.')
        for name in ('limit', 'player_limit', 'bio_limit'):
            if options[name] is not None and options[name] <= 0:
                raise CommandError(f'--{name.replace("_", "-")} must be positive.')
        try:
            conferences = selected_conferences(options['conference'] or ['all'])
        except SourceError as exc:
            raise CommandError(str(exc)) from exc
        sports = ['baseball', 'softball'] if options['sport'] == 'all' else [options['sport']]
        teams = RealTeam.objects.filter(sport__in=sports, conference_memberships__season=season,
            conference_memberships__sport=F('sport'), conference_memberships__conference__in=conferences,
            conference_memberships__conference__is_sample=False).exclude(conference__is_sample=True).distinct().order_by('sport', 'pk')
        if options['team']:
            teams = teams.filter(abbreviation__in=options['team'])
            missing = set(options['team']) - set(teams.values_list('abbreviation', flat=True))
            if missing:
                raise CommandError(f'No selected annual program membership for {sorted(missing)}.')
        if options['player']:
            selected = Player.objects.filter(pk__in=options['player'], season=season, real_team__in=teams)
            missing = set(options['player']) - set(selected.values_list('pk', flat=True))
            if missing:
                raise CommandError(f'No selected annual roster player for {sorted(missing)}.')
            teams = teams.filter(pk__in=selected.values('real_team_id'))
        teams = list(teams[:options['limit']] if options['limit'] else teams)
        if not teams:
            raise CommandError('No selected annual program memberships.')
        report = {'schema': 1, 'season': season, 'sports': sports, 'apply': options['apply'],
                  'include_bios': options['include_bios'], 'program_limit': options['limit'],
                  'player_limit': options['player_limit'], 'sources': [], 'failures': 0,
                  'bio_limit': options['bio_limit'],
                  'field_counts': {field: 0 for field in PROFILE_FIELDS}, 'profiles_written': 0, 'profiles_removed': 0}
        path = Path(options['report'])
        path.parent.mkdir(parents=True, exist_ok=True)
        for team in teams:
            item = {'team_id': team.pk, 'team': team.abbreviation, 'sport': team.sport, 'season': season}
            try:
                players = Player.objects.filter(real_team=team, season=season).order_by('pk')
                if options['player']:
                    players = players.filter(pk__in=options['player'])
                if options['player_limit']:
                    players = players[:options['player_limit']]
                records = list(players.values('pk', 'first_name', 'last_name', 'source_id', 'source_url', 'season'))
                if not records:
                    raise SourceError('No existing season roster identities; import the verified roster first.')
                if not team.roster_url:
                    raise SourceError('No configured official roster URL.')
                from league.catalog_sources import roster_source_url
                url = roster_source_url(team.roster_url, season=season, sport=team.sport)
                content = None
                try:
                    content = fetch_source(url, capture_dir=options['capture_dir'], refresh=options['refresh'],
                                           expected_hosts=school_source_hosts(url))
                    enriched = enrich_roster_profiles(content, records, source_url=url, season=season, sport=team.sport,
                        include_bios=options['include_bios'], bio_limit=options['bio_limit'],
                        capture_dir=options['capture_dir'], refresh=options['refresh'])
                except SourceError as exc:
                    # A reviewed document may replace unavailable or wrong-year
                    # HTML, never a contradiction in a valid season roster.
                    if content is not None and not isinstance(exc, ProfileSeasonMismatch):
                        raise
                    from league.profile_documents import enrich_document_profiles
                    enriched = enrich_document_profiles(records, athletics_url=team.roster_url,
                        season=season, sport=team.sport, capture_dir=options['capture_dir'],
                        refresh=options['refresh'])
                    if enriched is None:
                        raise
                    url = enriched.get('source_url', url)
                prepared = [record for record in enriched['records'] if record.get('profile', {}).get('source_fields')]
                snapshots = [record for record in enriched['records'] if record.get('profile', {}).get('source_fields')
                             or (record.get('profile', {}).get('source_url') and record['profile'].get('source_sha256'))]
                # Preview and apply share evidence validation. A preview must not
                # mark metadata ready that the storage boundary would reject.
                selected_players = Player.objects.filter(
                    pk__in=[record['pk'] for record in snapshots], season=season,
                    real_team=team).select_related('real_team').in_bulk()
                if len(selected_players) != len(snapshots):
                    raise SourceError('Selected player identities changed during profile discovery.')
                for record in snapshots:
                    validate_player_profile(selected_players[record['pk']], record['profile'], season=season)
                item.update(status='partial' if enriched['warnings'] else 'ok', source_url=url,
                            selected_players=len(records), profiles_found=len(prepared), counts=enriched['counts'],
                            biography_requests=enriched['biography_requests'],
                            biographies_unrequested=enriched['biographies_unrequested'],
                            warnings=enriched['warnings'], records=enriched['records'])
                if options['apply']:
                    from league.profile_storage import store_player_profile
                    written, removed = 0, 0
                    with transaction.atomic():
                        locked = {player.pk: player for player in Player.objects.select_for_update().filter(
                            pk__in=[record['pk'] for record in snapshots], season=season, real_team=team)}
                        if len(locked) != len(snapshots):
                            raise SourceError('Selected player identities changed during profile discovery.')
                        existing = set(PlayerProfile.objects.filter(player_id__in=locked).values_list('player_id', flat=True))
                        for record in snapshots:
                            player = locked[record['pk']]
                            if player.source_id != record['source_id'] or player.first_name != record['first_name'] or player.last_name != record['last_name']:
                                raise SourceError('Selected player identity changed during profile discovery.')
                            stored = store_player_profile(player, record['profile'], season=season)
                            if stored is not None:
                                written += 1
                            elif player.pk in existing and not PlayerProfile.objects.filter(player=player).exists():
                                removed += 1
                    item.update(profiles_written=written, profiles_removed=removed)
                    report['profiles_written'] += written
                    report['profiles_removed'] += removed
                for field, count in enriched['counts'].items():
                    report['field_counts'][field] += count
                self.stdout.write(f'{team.abbreviation} {team.sport}: {len(prepared)}/{len(records)} profiles prepared; {len(enriched["warnings"])} biography warnings.')
            except (SourceError, ValidationError, ValueError) as exc:
                item.update(status='error', error=str(exc))
                report['failures'] += 1
                self.stderr.write(f'{team.abbreviation}: {exc}')
            report['sources'].append(item)
            path.write_text(json.dumps(report, indent=2, default=str) + '\n', encoding='utf-8')
        if report['failures']:
            raise CommandError('Some roster profile sources failed. Review the source report.')
