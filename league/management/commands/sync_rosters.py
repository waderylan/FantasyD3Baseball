"""Import season roster identities from official school sources."""
import json
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from league.models import Player, RealTeam
from league.catalog_sources import ROSTER_POSITION_CORRECTIONS, roster_source_url
from league.ingestion import selected_conferences
from league.sources import SourceError, fetch_source, normalize_name, parse_roster, school_source_hosts, parse_program_logo
from league.roster_recovery import recover_roster


def roster_difference(team, records):
    """Report database rows absent from a complete official roster; never delete them."""
    seasons = {record['season'] for record in records}
    if len(seasons) != 1:
        raise SourceError('Complete roster comparison requires exactly one season.')
    source_ids = {record['source_id'] for record in records if record['source_id']}
    names = {(normalize_name(record['first_name']), normalize_name(record['last_name'])) for record in records}
    return [{'id': player.pk, 'first_name': player.first_name, 'last_name': player.last_name,
             'source_id': player.source_id, 'source_url': player.source_url}
            for player in Player.objects.filter(real_team=team, season=next(iter(seasons)))
            if (player.source_id and player.source_id not in source_ids)
            or (not player.source_id and (normalize_name(player.first_name), normalize_name(player.last_name)) not in names)]


def store_roster(team, records, *, complete_source=False):
    """Atomically upsert one validated team roster; preserve absent/historical players."""
    created = updated = 0
    with transaction.atomic():
        team = RealTeam.objects.select_for_update().get(pk=team.pk)
        for source_record in records:
            record = {key: value for key, value in source_record.items() if key != 'profile'}
            candidates = Player.objects.filter(real_team=team, season=record['season'])
            player = candidates.filter(source_id=record['source_id']).first() if record['source_id'] else None
            if player is None:
                matches = [item for item in candidates if normalize_name(item.first_name) == normalize_name(record['first_name'])
                           and normalize_name(item.last_name) == normalize_name(record['last_name'])]
                if record['source_id'] and complete_source:
                    matches = [item for item in matches if not item.source_id]
                if len(matches) > 1:
                    raise SourceError(f'Ambiguous existing roster identity: {record["first_name"]} {record["last_name"]}.')
                player = matches[0] if matches else None
            if player is None:
                player = Player(real_team=team, **record)
                player.full_clean()
                player.save()
                created += 1
            else:
                if player.source_id and record['source_id'] and player.source_id != record['source_id']:
                    raise SourceError(f'Source ID changed for {player}; verify identity in admin.')
                for field, value in record.items():
                    if field in ('source_id', 'source_url', 'photo_url') and not value and getattr(player, field):
                        continue
                    setattr(player, field, value)
                player.full_clean()
                player.save(update_fields=list(record))
                updated += 1
            if 'profile' in source_record:
                from league.profile_storage import store_player_profile
                store_player_profile(player, source_record['profile'], season=record['season'])
    result = {'created': created, 'updated': updated}
    if complete_source:
        result['unverified_database_players'] = roster_difference(team, records)
    return result


class Command(BaseCommand):
    help = 'Import official Sidearm baseball rosters by conference and season.'

    def add_arguments(self, parser):
        parser.add_argument('--season', type=int, required=True)
        parser.add_argument('--sport', choices=['baseball', 'softball'], default='baseball')
        parser.add_argument('--conference', action='append', help='Conference slug; repeat for several.')
        parser.add_argument('--team', action='append', help='Exact real team abbreviation; repeat for several.')
        parser.add_argument('--capture-dir')
        parser.add_argument('--report')
        parser.add_argument('--dry-run', action='store_true')
        parser.add_argument('--refresh', action='store_true')
        parser.add_argument('--allow-unknown-positions', action='store_true', help='Import unresolved positions as ineligible UNK records.')

    def handle(self, *args, **options):
        season = options['season']
        if not 1900 <= season <= 2200:
            raise CommandError('Season must be a four-digit year between 1900 and 2200.')
        membership_filters = {'conference_memberships__season': season, 'conference_memberships__sport': options['sport']}
        if options['conference']:
            try:
                membership_filters['conference_memberships__conference__in'] = selected_conferences(options['conference'])
            except SourceError as exc:
                raise CommandError(str(exc)) from exc
        teams = RealTeam.objects.filter(sport=options['sport'], **membership_filters).exclude(roster_url='').order_by('name')
        if options['team']:
            teams = teams.filter(abbreviation__in=options['team'])
            missing = set(options['team']) - set(teams.values_list('abbreviation', flat=True))
            if missing:
                raise CommandError(f'No configured season roster source for {sorted(missing)}. Run setup_catalog first.')
        if not teams.exists():
            raise CommandError('No configured roster sources. Run setup_catalog --season 2026 first.')
        report = {'season': season, 'sport': options['sport'], 'dry_run': options['dry_run'], 'sources': [], 'failures': 0}
        for team in teams:
            url = roster_source_url(team.roster_url, season=season, sport=options['sport'])
            item = {'team': team.abbreviation, 'url': url}
            try:
                corrections = ROSTER_POSITION_CORRECTIONS.get((team.abbreviation, options['sport'], season), {})
                overrides = {key: value['position'] for key, value in corrections.items()}
                try:
                    content = fetch_source(url, capture_dir=options['capture_dir'], refresh=options['refresh'], expected_hosts=school_source_hosts(team.roster_url))
                    records = parse_roster(content, source_url=url, season=season, sport=options['sport'], position_overrides=overrides)
                    logo_url = parse_program_logo(content, source_url=url)
                except SourceError as primary:
                    item['primary_error'] = str(primary)
                    recovered = recover_roster(team, season=season, sport=options['sport'], capture_dir=options['capture_dir'],
                                                refresh=options['refresh'], position_overrides=overrides,
                                                allow_unknown_positions=options['allow_unknown_positions'])
                    records = recovered['records']
                    logo_url = recovered.get('logo_url', '')
                    item.update(url=recovered['url'], recovery=recovered['provenance'])
                item['unknown_positions'] = [{'source_id': row['source_id'], 'first_name': row['first_name'],
                                               'last_name': row['last_name'], 'source_url': row['source_url']}
                                              for row in records if row['position'] == 'UNK']
                if corrections:
                    item['position_corrections'] = corrections
                if options['dry_run']:
                    result = {'unverified_database_players': roster_difference(team, records)}
                else:
                    with transaction.atomic():
                        result = store_roster(team, records, complete_source=True)
                        if logo_url and team.logo_url != logo_url:
                            team.logo_url = logo_url
                            team.full_clean()
                            team.save(update_fields=['logo_url'])
                item['logo_url'] = logo_url
                item['photo_urls'] = sum(bool(row.get('photo_url')) for row in records)
                item.update(status='ok', players=len(records), **result)
                if result.get('unverified_database_players'):
                    item['status'] = 'unverified'
                    report['failures'] += 1
                    self.stderr.write(f'{team.abbreviation}: {len(result["unverified_database_players"])} database players are absent from the official roster; review the report.')
                self.stdout.write(f'{team.abbreviation}: {len(records)} players validated.')
            except (SourceError, ValueError, ValidationError) as exc:
                item.update(status='error', error=str(exc))
                report['failures'] += 1
                self.stderr.write(f'{team.abbreviation}: {exc}')
            report['sources'].append(item)
        if options['report']:
            Path(options['report']).write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        if report['failures']:
            raise CommandError(f'{report["failures"]} roster sources or database comparisons need review. See the report for exact player identities.')
