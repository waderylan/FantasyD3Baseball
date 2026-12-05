"""Discover official season memberships and verified school roster sources."""
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from league.catalog_discovery import apply_discovery, discover_conference
from league.ingestion import selected_conferences
from league.sources import SourceError


class Command(BaseCommand):
    help = 'Discover official season membership and roster sources; output a reviewable manifest, optionally apply it.'

    def add_arguments(self, parser):
        parser.add_argument('--season', type=int, required=True)
        parser.add_argument('--sport', choices=['baseball', 'softball'], default='baseball')
        parser.add_argument('--conference', action='append')
        parser.add_argument('--output', required=True)
        parser.add_argument('--capture-dir', required=True)
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--allow-removals', action='store_true')
        parser.add_argument('--use-cache', action='store_true', help='Reuse captures instead of refreshing official standings and rosters.')
        parser.add_argument('--allow-unknown-positions', action='store_true')
        parser.add_argument('--include-played-identities', action='store_true',
                            help='Verify school season-stat identity links and stage athletes omitted from primary rosters; imports metadata only.')

    def handle(self, *args, **options):
        if not 1900 <= options['season'] <= 2200:
            raise CommandError('Season must be between 1900 and 2200.')
        try:
            conferences = selected_conferences(options['conference'])
        except SourceError as exc:
            raise CommandError(str(exc)) from exc
        output = {'schema': 1, 'season': options['season'], 'sport': options['sport'], 'conferences': [], 'failures': 0}
        for conference in conferences:
            try:
                report = discover_conference(conference, season=options['season'], sport=options['sport'],
                                               capture_dir=options['capture_dir'], refresh=not options['use_cache'],
                                               allow_unknown_positions=options['allow_unknown_positions'],
                                               include_played_identities=options['include_played_identities'])
                if options['apply']:
                    apply_discovery(conference, report, capture_dir=options['capture_dir'], allow_removals=options['allow_removals'])
                    report['applied'] = True
                output['failures'] += report['failures'] + len(report.get('completeness_limitations', []))
                output['conferences'].append(report)
                self.stdout.write(f'{conference}: {len(report["members"])} schools discovered; {report["failures"]} unresolved; '
                                  f'{len(report.get("completeness_limitations", []))} played-identity coverage limitations.')
            except SourceError as exc:
                output['conferences'].append({'conference': conference.slug, 'error': str(exc), 'applied': False})
                output['failures'] += 1
                self.stderr.write(f'{conference}: {exc}')
            Path(options['output']).write_text(json.dumps(output, indent=2) + '\n', encoding='utf-8')
        if output['failures']:
            raise CommandError(f'{output["failures"]} sources or schools need review. See {options["output"]}.')
