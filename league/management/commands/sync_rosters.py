"""Import season roster identities from official school sources."""
import json
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from league.models import Player, RealTeam
from league.catalog_sources import ROSTER_POSITION_CORRECTIONS
from league.sources import SourceError, fetch_source, normalize_name, parse_roster


def store_roster(team, records):
    """Atomically upsert one validated team roster; preserve absent/historical players."""
    created = updated = 0
    with transaction.atomic():
        team = RealTeam.objects.select_for_update().get(pk=team.pk)
        for record in records:
            candidates = Player.objects.filter(real_team=team, season=record['season'])
            player = candidates.filter(source_id=record['source_id']).first() if record['source_id'] else None
            if player is None:
                matches = [item for item in candidates if normalize_name(item.first_name) == normalize_name(record['first_name'])
                           and normalize_name(item.last_name) == normalize_name(record['last_name'])]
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
    return {'created': created, 'updated': updated}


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

    def handle(self, *args, **options):
        season = options['season']
        if not 1900 <= season <= 2200:
            raise CommandError('Season must be a four-digit year between 1900 and 2200.')
        teams = RealTeam.objects.filter(sport=options['sport']).exclude(roster_url='').order_by('name')
        if options['conference']:
            teams = teams.filter(conference_memberships__conference__slug__in=options['conference'],
                                 conference_memberships__season=season)
        if options['team']:
            teams = teams.filter(abbreviation__in=options['team'])
            missing = set(options['team']) - set(teams.values_list('abbreviation', flat=True))
            if missing:
                raise CommandError(f'No configured season roster source for {sorted(missing)}. Run setup_catalog first.')
        if not teams.exists():
            raise CommandError('No configured roster sources. Run setup_catalog --season 2026 first.')
        report = {'season': season, 'dry_run': options['dry_run'], 'sources': [], 'failures': 0}
        for team in teams:
            url = team.roster_url.format(season=season)
            item = {'team': team.abbreviation, 'url': url}
            try:
                content = fetch_source(url, capture_dir=options['capture_dir'], refresh=options['refresh'])
                corrections = ROSTER_POSITION_CORRECTIONS.get((team.abbreviation, options['sport'], season), {})
                records = parse_roster(content, source_url=url, season=season, sport=options['sport'],
                                       position_overrides={key: value['position'] for key, value in corrections.items()})
                if corrections:
                    item['position_corrections'] = corrections
                result = {} if options['dry_run'] else store_roster(team, records)
                item.update(status='ok', players=len(records), **result)
                self.stdout.write(f'{team.abbreviation}: {len(records)} players validated.')
            except (SourceError, ValueError, ValidationError) as exc:
                item.update(status='error', error=str(exc))
                report['failures'] += 1
                self.stderr.write(f'{team.abbreviation}: {exc}')
            report['sources'].append(item)
        if options['report']:
            Path(options['report']).write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        if report['failures']:
            raise CommandError(f'{report["failures"]} roster sources failed; successful team imports were retained. See report for coverage.')
