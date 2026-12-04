"""Add verified played-athlete identities absent from current roster sources."""
import json
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db.models import F

from league.ingestion import selected_conferences
from league.models import RealTeam
from league.roster_supplements import discover_stat_identities, store_supplements, supplement_records
from league.sources import SourceError


class Command(BaseCommand):
    help = 'Supplement season rosters from exact official played-athlete statistics links; unknown positions require explicit opt-in.'

    def add_arguments(self, parser):
        parser.add_argument('--season', required=True, type=int)
        parser.add_argument('--sport', choices=['baseball', 'softball', 'all'], default='all')
        parser.add_argument('--conference', action='append')
        parser.add_argument('--team', action='append')
        parser.add_argument('--capture-dir')
        parser.add_argument('--report', required=True)
        parser.add_argument('--refresh', action='store_true')
        parser.add_argument('--dry-run', action='store_true')
        parser.add_argument('--allow-unknown-positions', action='store_true')

    def handle(self, *args, **options):
        season = options['season']
        if not 1900 <= season <= 2200:
            raise CommandError('Season must be between 1900 and 2200.')
        try:
            conferences = selected_conferences(options['conference'] or ['all'])
        except SourceError as exc:
            raise CommandError(str(exc)) from exc
        sports = ['baseball', 'softball'] if options['sport'] == 'all' else [options['sport']]
        teams = RealTeam.objects.filter(sport__in=sports, conference_memberships__season=season,
            conference_memberships__sport=F('sport'), conference_memberships__conference__in=conferences,
            conference_memberships__conference__is_sample=False).distinct().order_by('sport', 'abbreviation')
        if options['team']:
            teams = teams.filter(abbreviation__in=options['team'])
            missing = set(options['team']) - set(teams.values_list('abbreviation', flat=True))
            if missing:
                raise CommandError(f'No selected annual program membership for {sorted(missing)}.')
        if not teams.exists():
            raise CommandError('No selected annual program memberships.')
        report = {'season': season, 'sports': sports, 'dry_run': options['dry_run'], 'sources': [], 'failures': 0,
                  'unknown_position_opt_in': options['allow_unknown_positions']}
        path = Path(options['report'])
        path.parent.mkdir(parents=True, exist_ok=True)
        for team in teams:
            item = {'team': team.abbreviation, 'sport': team.sport, 'season': season}
            try:
                source = discover_stat_identities(team, season=season, capture_dir=options['capture_dir'], refresh=options['refresh'])
                prepared = supplement_records(team, source['identities'], season=season, capture_dir=options['capture_dir'],
                    refresh=options['refresh'], allow_unknown_positions=options['allow_unknown_positions'])
                item.update(status='needs_review' if source['unresolved_rows'] else 'ok', url=source['url'], sha256=source['sha256'],
                    played_identities=len(source['identities']), unresolved_rows=source['unresolved_rows'],
                    source_failures=source['source_failures'], records=prepared['records'], provenance=prepared['provenance'],
                    alias_candidates=prepared['alias_candidates'])
                result = {'would_import': len(prepared['records'])} if options['dry_run'] else store_supplements(team, prepared['records'])
                item.update(result)
                report['failures'] += len(source['unresolved_rows'])
                self.stdout.write(f'{team.abbreviation} {team.sport}: {len(prepared["records"])} verified supplements prepared.')
            except (SourceError, ValidationError) as exc:
                item.update(status='error', error=str(exc))
                report['failures'] += 1
                self.stderr.write(f'{team.abbreviation}: {exc}')
            report['sources'].append(item)
            path.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        if report['failures']:
            raise CommandError('Some statistics supplements remain unverified. Review the source report.')
