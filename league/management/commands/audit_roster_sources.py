"""Read-only, repeatable official membership and roster source audit."""
import datetime as dt
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from types import SimpleNamespace

from django.core.management.base import BaseCommand, CommandError

from league.catalog_discovery import discover_roster_source, standings_for_season
from league.catalog_expansion import EXPANDED_CONFERENCES, EXPANSION_TEAM_ALIASES
from league.catalog_sources import CONFERENCES, ROSTER_POSITION_CORRECTIONS, conference_teams, school_aliases
from league.roster_recovery import recover_roster
from league.sources import SourceError, capture_source, fetch_source, normalize_name, parse_roster, read_capture, school_source_hosts


class Command(BaseCommand):
    help = 'Audit official season membership and every configured roster without database writes.'

    def add_arguments(self, parser):
        parser.add_argument('--season', type=int, required=True)
        parser.add_argument('--sport', choices=['baseball', 'softball', 'all'], default='all')
        parser.add_argument('--conference', action='append')
        parser.add_argument('--team', action='append')
        parser.add_argument('--capture-dir', required=True)
        parser.add_argument('--report', required=True)
        parser.add_argument('--refresh', action='store_true')
        parser.add_argument('--allow-unknown-positions', action='store_true')
        parser.add_argument('--workers', type=int, default=4)
        parser.add_argument('--fixture-dir', help='Export compressed source captures and audit for offline replay.')

    def handle(self, *args, **options):
        season = options['season']
        if not 1900 <= season <= 2200:
            raise CommandError('Season must be between 1900 and 2200.')
        if not 1 <= options['workers'] <= 8:
            raise CommandError('Workers must be between 1 and 8.')
        registry = {**CONFERENCES, **EXPANDED_CONFERENCES}
        selected = options['conference'] or list(registry)
        if set(selected) - set(registry):
            raise CommandError('Unknown conference selection.')
        sports = ['baseball', 'softball'] if options['sport'] == 'all' else [options['sport']]
        report = {'schema': 1, 'season': season, 'started_at': dt.datetime.now(dt.timezone.utc).isoformat(),
                  'parser_sha256': hashlib.sha256((Path(__file__).resolve().parents[2] / 'sources.py').read_bytes()).hexdigest(),
                  'recovery_sha256': hashlib.sha256((Path(__file__).resolve().parents[2] / 'roster_recovery.py').read_bytes()).hexdigest(),
                  'allow_unknown_positions': options['allow_unknown_positions'], 'memberships': [], 'sources': [], 'failures': 0}
        jobs = []
        for slug in selected:
            config = registry[slug]
            conference = SimpleNamespace(slug=slug, website_url=config['website_url'])
            for sport in sports:
                programs = (config['teams' if sport == 'baseball' else 'softball_teams']
                            if slug in EXPANDED_CONFERENCES else conference_teams(slug, sport))
                case = {'conference': slug, 'sport': sport, 'status': 'error'}
                try:
                    standings_url, members = standings_for_season(conference, season=season, sport=sport,
                        capture_dir=options['capture_dir'], refresh=options['refresh'])
                    labels = {normalize_name(member['label']): member['label'] for member in members}
                    matched = set()
                    for name, abbreviation, domain in programs:
                        aliases = [name, *school_aliases(name, abbreviation), *EXPANSION_TEAM_ALIASES.get(abbreviation, [])]
                        matches = set(labels) & {normalize_name(value) for value in aliases}
                        if len(matches) != 1 or matches & matched:
                            raise SourceError(f'No unique official standings identity for {name}.')
                        matched.update(matches)
                    if matched != set(labels):
                        raise SourceError(f'Unconfigured official standings members: {sorted(set(labels) - matched)}.')
                    case.update(status='verified', url=standings_url, members=[member['label'] for member in members])
                    for name, abbreviation, domain in programs:
                        if not options['team'] or abbreviation in options['team']:
                            jobs.append((slug, sport, name, abbreviation, domain))
                except SourceError as exc:
                    case['error'] = str(exc)
                    report['failures'] += 1
                report['memberships'].append(case)
                self._save(report, options['report'])
        with ThreadPoolExecutor(max_workers=options['workers']) as executor:
            futures = [executor.submit(self._audit, job, options) for job in jobs]
            for future in as_completed(futures):
                result = future.result()
                report['sources'].append(result)
                if result['status'] != 'verified':
                    report['failures'] += 1
                self.stdout.write(f"{result['conference']} {result['sport']} {result['team']}: {result['status']} ({result.get('players', 0)} players)")
                self._save(report, options['report'])
        report['finished_at'] = dt.datetime.now(dt.timezone.utc).isoformat()
        report['sources'].sort(key=lambda item: (item['conference'], item['sport'], item['team']))
        report['summary'] = {'memberships_verified': sum(len(case.get('members', [])) for case in report['memberships'] if case['status'] == 'verified'),
                             'rosters_verified': sum(item['status'] == 'verified' for item in report['sources']),
                             'rosters_with_pending_positions': sum(item['status'] == 'pending_positions' for item in report['sources']),
                             'rosters_blocked': sum(item['status'] == 'blocked' for item in report['sources'])}
        self._save(report, options['report'])
        if options['fixture_dir']:
            self._export_fixtures(report, options['capture_dir'], options['fixture_dir'])
        if report['failures']:
            raise CommandError(f"{report['failures']} sources need review; report: {options['report']}")

    def _save(self, report, filename):
        path = Path(filename)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')

    def _audit(self, job, options):
        slug, sport, name, abbreviation, domain = job
        result = {'conference': slug, 'sport': sport, 'name': name, 'team': abbreviation,
                  'athletics_url': 'https://' + domain + '/', 'status': 'blocked'}
        corrections = ROSTER_POSITION_CORRECTIONS.get((abbreviation, sport, options['season']), {})
        overrides = {key: value['position'] for key, value in corrections.items()}
        try:
            try:
                roster = discover_roster_source(athletics_url=result['athletics_url'], existing_url='',
                    season=options['season'], sport=sport, capture_dir=options['capture_dir'],
                    refresh=options['refresh'], position_overrides=overrides)
                records = parse_roster(fetch_source(roster['url'], capture_dir=options['capture_dir'], expected_hosts=school_source_hosts(result['athletics_url'])),
                    source_url=roster['url'], season=options['season'], sport=sport, position_overrides=overrides)
                proof = list(corrections.values())
            except SourceError as primary:
                result['primary_error'] = str(primary)
                recovered = recover_roster(athletics_url=result['athletics_url'], season=options['season'], sport=sport,
                    capture_dir=options['capture_dir'], refresh=options['refresh'], position_overrides=overrides,
                    allow_unknown_positions=options['allow_unknown_positions'])
                roster, records, proof = recovered, recovered['records'], recovered['provenance']
            unknown = [{key: player[key] for key in ('first_name', 'last_name', 'source_id', 'source_url')}
                       for player in records if player['position'] == 'UNK']
            result.update(status='pending_positions' if unknown else 'verified', url=roster['url'], players=len(records),
                          photos=sum(bool(record['photo_url']) for record in records), provenance=proof,
                          pending_positions=unknown)
        except SourceError as exc:
            result['error'] = str(exc)
        return result

    def _export_fixtures(self, report, capture_dir, fixture_dir):
        destination = Path(fixture_dir)
        destination.mkdir(parents=True, exist_ok=True)
        manifest = {'audit': report, 'captures': {}}
        for index in sorted(Path(capture_dir).glob('url-*.index.json')):
            pointer = json.loads(index.read_text(encoding='utf-8'))
            if Path(pointer['metadata']).name != pointer['metadata']:
                raise CommandError('Invalid source cache metadata path.')
            content, original = read_capture(index.parent / pointer['metadata'])
            metadata = capture_source(content, url=original['url'], directory=destination,
                                      content_type=original['content_type'], compress=True)
            metadata['fetched_at'] = original['fetched_at']
            (destination / metadata['metadata_file']).write_text(json.dumps(metadata, indent=2) + '\n', encoding='utf-8')
            manifest['captures'][pointer.get('requested_url', original['url'])] = {
                'metadata': metadata['metadata_file'],
                'final_url': pointer.get('final_url', original['url']),
                'transport': pointer.get('transport', 'http'),
            }
        (destination / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
