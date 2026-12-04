import datetime as dt
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from league.ingestion import date_argument, discover_games, schedule_snapshot_plan, selected_conferences, store_schedule
from league.sources import SourceError


class Command(BaseCommand):
    help = 'Import official conference schedules using Sidearm calendar data.'

    def add_arguments(self, parser):
        parser.add_argument('--conference', action='append')
        parser.add_argument('--season', type=int, default=dt.date.today().year)
        parser.add_argument('--sport', choices=['baseball', 'softball', 'all'], default='baseball')
        parser.add_argument('--start-date')
        parser.add_argument('--end-date')
        parser.add_argument('--capture-dir')
        parser.add_argument('--report')
        parser.add_argument('--dry-run', action='store_true')
        parser.add_argument('--refresh', action='store_true')
        parser.add_argument('--allow-empty-snapshot', action='store_true', help='Allow a complete empty feed to retire existing schedules in its explicit scope.')

    def handle(self, *args, **options):
        try:
            season = options['season']
            start = date_argument(options['start_date']) if options['start_date'] else dt.date(season, 1, 1)
            end = date_argument(options['end_date']) if options['end_date'] else dt.date(season, 12, 31)
            if start > end or start.year != season or end.year != season:
                raise SourceError('Start and end dates must be ordered within the selected season.')
            conferences = selected_conferences(options['conference'])
        except (SourceError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        report = {'season': season, 'sport': options['sport'], 'dry_run': options['dry_run'], 'sources': [], 'failures': 0}
        sports = ['baseball', 'softball'] if options['sport'] == 'all' else [options['sport']]
        for conference, sport in [(conference, sport) for conference in conferences for sport in sports]:
            item = {'conference': conference.slug, 'sport': sport}
            try:
                source_errors = []
                games = discover_games(conference, sport=sport, start=start, end=end, capture_dir=options['capture_dir'], refresh=options['refresh'], source_errors=source_errors)
                snapshot_options = {'sport': sport, 'start': start, 'end': end, 'source_errors': source_errors,
                                    'allow_empty': options['allow_empty_snapshot']}
                result = schedule_snapshot_plan(conference, games, **snapshot_options) if options['dry_run'] else store_schedule(conference, games, complete=True, **snapshot_options)
                validated = len(games) - len(result['quarantined_events'])
                item.update(status='needs_review' if source_errors else 'ok', games=len(games), validated_games=validated, source_errors=source_errors, **result)
                report['failures'] += len(source_errors)
                if result.get('removals_blocked') and not source_errors:
                    report['failures'] += 1
                    item['status'] = 'needs_review'
                self.stdout.write(f'{conference.name} {sport}: {validated} games validated; {len(result["quarantined_events"])} identity conflicts quarantined.')
            except SourceError as exc:
                item.update(status='error', error=str(exc))
                report['failures'] += 1
                self.stderr.write(f'{conference.name}: {exc}')
            report['sources'].append(item)
        if options['report']:
            Path(options['report']).write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        if report['failures']:
            raise CommandError(f'{report["failures"]} conference schedule sources failed.')
