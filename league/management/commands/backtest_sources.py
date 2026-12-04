"""Replay captured sources against independently recorded expectations."""
import datetime as dt
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from league.sources import SourceError, parse_boxscore, parse_calendar_json, parse_roster, parse_season_totals, read_capture


def replay_manifest(path):
    path = Path(path)
    manifest = json.loads(path.read_text(encoding='utf-8'))
    if manifest.get('schema') != 1 or not isinstance(manifest.get('cases'), list) or not manifest['cases']:
        raise SourceError('Backtest manifest must have schema=1 and a nonempty cases list.')
    report = {'schema': 1, 'cases': [], 'passed': 0, 'failed': 0}
    for case in manifest['cases']:
        item = {'name': case['name'], 'kind': case['kind']}
        try:
            content, metadata = read_capture(path.parent / case['capture'])
            if case['kind'] == 'roster':
                records = parse_roster(content, source_url=metadata['url'], season=case['season'], sport=case.get('sport', 'baseball'),
                                       position_overrides=case.get('position_overrides'))
                actual = {'players': len(records), 'photos': sum(bool(record['photo_url']) for record in records)}
            elif case['kind'] == 'calendar':
                source_errors = []
                games = parse_calendar_json(content, conference_slug=case['conference'], source_url=metadata['url'],
                                             sport=case.get('sport', 'baseball'), start=dt.date.fromisoformat(case['start']),
                                             end=dt.date.fromisoformat(case['end']), errors=source_errors)
                actual = {'games': len(games), 'finished': sum(game['status'] == 'FINAL' for game in games),
                          'box_scores': sum(bool(game['box_score_url']) for game in games),
                          'doubleheader_games': sum(game['game_number'] > 1 for game in games)}
                if 'source_errors' in case['expected']:
                    actual['source_errors'] = len(source_errors)
                elif source_errors:
                    raise SourceError(f'{len(source_errors)} unexpected calendar source errors: {source_errors}')
            elif case['kind'] == 'boxscore':
                parsed = parse_boxscore(content, teams=case['teams'], game_date=dt.date.fromisoformat(case['date']) if case.get('date') else None,
                                         sport=case.get('sport'))
                actual = {'hitting_rows': sum(map(len, parsed['hitting'].values())),
                          'pitching_rows': sum(map(len, parsed['pitching'].values())), 'totals': parsed['totals']}
                # Expected player-level extras guard notes parsing that team totals omit.
                for sample in case.get('player_checks', []):
                    candidates = parsed[sample['kind']][sample['team']]
                    found = [record for record in candidates if record['first_name'] == sample['first_name'] and record['last_name'] == sample['last_name']]
                    if len(found) != 1 or any(found[0].get(field) != expected for field, expected in sample['stats'].items()):
                        raise SourceError(f'Player stat expectation failed: {sample["first_name"]} {sample["last_name"]}.')
            elif case['kind'] == 'season_totals':
                actual = parse_season_totals(content, season=case['season'], sport=case['sport'])
            else:
                raise SourceError(f'Unknown backtest case kind {case["kind"]!r}.')
            if actual != case['expected']:
                raise SourceError(f'Expected {case["expected"]!r}, got {actual!r}.')
            item.update(status='passed', actual=actual)
            report['passed'] += 1
        except (SourceError, KeyError, ValueError, OSError) as exc:
            item.update(status='failed', error=str(exc))
            report['failed'] += 1
        report['cases'].append(item)
    return report


class Command(BaseCommand):
    help = 'Replay captured source fixtures and check independent source totals and coverage. Makes no database changes.'

    def add_arguments(self, parser):
        parser.add_argument('--manifest', default=str(Path(__file__).resolve().parents[2] / 'source_fixtures' / '2026' / 'manifest.json'))
        parser.add_argument('--report')

    def handle(self, *args, **options):
        try:
            report = replay_manifest(options['manifest'])
        except (OSError, ValueError, SourceError) as exc:
            raise CommandError(str(exc)) from exc
        if options['report']:
            Path(options['report']).write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        for case in report['cases']:
            self.stdout.write(f'{case["status"]}: {case["name"]}' + (f': {case["error"]}' if case.get('error') else ''))
        self.stdout.write(f'{report["passed"]} source cases passed; {report["failed"]} failed.')
        if report['failed']:
            raise CommandError('Captured-source backtest failed.')
