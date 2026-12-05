"""Import complete validated games from official conference sources."""
import datetime as dt
import hashlib
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from league.ingestion import TeamIdentityConflict, date_argument, discover_games, prepare_game_logs, resolve_team, schedule_snapshot_plan, selected_conferences, store_game, store_schedule, validate_game_totals
from league.models import ConferenceMembership
from league.game_processing import prepare_source_game
from league.sources import SourceError, fetch_source, parse_boxscore
from league.source_recovery import iter_boxscore_recoveries


def read_game(game, options, *, phase=None, content_sink=None):
    mark = phase or (lambda value: None)
    mark('source_identity')
    if not game['box_score_url']:
        raise SourceError('Finished fixture has no box score URL.')
    aliases = {}
    for side in ('away', 'home'):
        name = game[side + '_team_name']
        values = list((game.get(side + '_source') or {}).get('aliases', []))
        try:
            team = resolve_team(name, sport=options['sport'], athletics_url=(game.get(side + '_source') or {}).get('athletics_url'))
            values.extend([team.abbreviation, *team.aliases])
        except TeamIdentityConflict:
            raise
        except SourceError:
            pass
        aliases[name] = values
    mark('fetch')
    fetch_options = {'capture_dir': options['capture_dir'], 'refresh': options['refresh']}
    if options.get('expected_hosts'):
        fetch_options['expected_hosts'] = options['expected_hosts']
    replacement = (game.get('source_details') or {}).get('reviewed_fixture_replacement')
    if replacement:
        from league.sources import school_source_hosts
        fetch_options['expected_hosts'] = school_source_hosts(replacement['canonical_url'])
    content = fetch_source(game['box_score_url'], **fetch_options)
    if content_sink:
        content_sink(content)
    from league.calendar_reviews import validate_reviewed_replacement
    validate_reviewed_replacement(game, content)
    mark('parse')
    parsed = parse_boxscore(content, teams=aliases, game_date=game['date'], sport=options['sport'])
    mark('calendar_scores')
    validate_game_totals(parsed, game)
    if any((game.get('source_details') or {}).get(key) for key in
           ('reviewed_fixture_replacement', 'reviewed_fixture_correction')):
        from league.published_totals import compare_published_totals
        compare_published_totals(content, parsed)
    return parsed


class Command(BaseCommand):
    help = 'Import HTML box scores from official baseball or softball conference calendars.'

    def add_arguments(self, parser):
        parser.add_argument('--conference', action='append')
        parser.add_argument('--season', type=int, default=dt.date.today().year)
        parser.add_argument('--sport', choices=['baseball', 'softball'], default='baseball')
        parser.add_argument('--start-date')
        parser.add_argument('--end-date')
        parser.add_argument('--capture-dir')
        parser.add_argument('--report')
        parser.add_argument('--dry-run', action='store_true')
        parser.add_argument('--force', action='store_true')
        parser.add_argument('--refresh', action='store_true', help='Refresh captured source responses.')
        parser.add_argument('--limit', type=int, help='Process at most this many finished games per conference.')
        parser.add_argument('--url', help='Process only this exact box score URL found in the selected calendar window.')
        parser.add_argument('--retry-report', help='Retry only failed game events from a previous statistics report; calendar snapshots remain complete.')
        parser.add_argument('--include-known-opponents', action='store_true',
                            help='Include player rows from every verified non-sample annual program in this sport and season.')

    def handle(self, *args, **options):
        try:
            season = options['season']
            today = dt.date.today()
            end = date_argument(options['end_date']) if options['end_date'] else today if today.year == season else dt.date(season, 12, 31)
            start = date_argument(options['start_date']) if options['start_date'] else max(dt.date(season, 1, 1), end - dt.timedelta(days=3))
            if start > end or start.year != season or end.year != season:
                raise SourceError('Start and end dates must be ordered within the selected season.')
            if options['limit'] is not None and options['limit'] < 1:
                raise SourceError('Limit must be positive.')
            conferences = selected_conferences(options['conference'])
            if any(conference.is_sample for conference in conferences):
                raise SourceError('Sample conferences cannot import official statistics.')
            annual_programs = ConferenceMembership.objects.filter(season=season, sport=options['sport'],
                team__sport=options['sport'], conference__is_sample=False).exclude(team__conference__is_sample=True)
            if not options['include_known_opponents']:
                annual_programs = annual_programs.filter(conference__in=conferences)
            imported_teams = set(annual_programs.values_list('team_id', flat=True))
            retry_events = None
            retry_hash = None
            if options['retry_report']:
                if options['url'] or options['limit']:
                    raise SourceError('Use --retry-report without --url or --limit.')
                payload = Path(options['retry_report']).read_bytes()
                previous = json.loads(payload)
                if not isinstance(previous, dict) or previous.get('season') != season or previous.get('sport') != options['sport'] or not isinstance(previous.get('games'), list):
                    raise SourceError('Retry report must match the selected season and sport and contain game outcomes.')
                retry_events = {}
                selected = {conference.slug for conference in conferences}
                seen_selected = False
                for item in previous['games']:
                    if not isinstance(item, dict) or item.get('status') not in {'ok', 'error'}:
                        raise SourceError('Retry report contains an invalid game outcome.')
                    conference = item.get('conference')
                    if conference not in selected:
                        continue
                    seen_selected = True
                    event = item.get('event')
                    prefix = f'{conference}:{options["sport"]}:'
                    if not isinstance(event, str) or not event.startswith(prefix) or len(event) == len(prefix):
                        raise SourceError('Retry game event is outside its conference and sport namespace.')
                    date = date_argument(item.get('date', ''))
                    if date.year != season:
                        raise SourceError('Retry game date is outside the selected season.')
                    if item['status'] == 'error' and start <= date <= end:
                        if event in retry_events:
                            raise SourceError('Retry report contains a duplicate failed game event.')
                        retry_events[event] = item
                if not seen_selected:
                    raise SourceError('Retry report has no game outcomes for the selected conferences; rerun the full scope.')
                retry_hash = hashlib.sha256(payload).hexdigest()
        except (SourceError, ValueError, OSError, TypeError) as exc:
            raise CommandError(str(exc)) from exc
        report = {'season': season, 'sport': options['sport'], 'dry_run': options['dry_run'],
                  'games': [], 'discovery': [], 'failures': 0,
                  'player_scope': {'include_known_opponents': options['include_known_opponents'],
                                   'team_ids': sorted(imported_teams)}}
        if retry_events is not None:
            report['retry'] = {'report_sha256': retry_hash, 'selected_events': sorted(retry_events)}
        for conference in conferences:
            try:
                source_errors = []
                games = discover_games(conference, sport=options['sport'], start=start, end=end, capture_dir=options['capture_dir'], refresh=options['refresh'], source_errors=source_errors)
                snapshot_options = {'sport': options['sport'], 'start': start, 'end': end, 'source_errors': source_errors}
                schedule_result = schedule_snapshot_plan(conference, games, **snapshot_options) if options['dry_run'] else store_schedule(conference, games, complete=True, **snapshot_options)
                report['failures'] += len(source_errors)
                if schedule_result.get('removals_blocked') and not source_errors:
                    report['failures'] += 1
                finished = [game for game in games if game['status'] == 'FINAL']
                report['discovery'].append({'conference': conference.slug, 'scheduled': len(games),
                                             'finished': len(finished), 'with_boxscore': sum(bool(game['box_score_url']) for game in finished),
                                             'source_errors': source_errors, 'schedule_snapshot': schedule_result})
            except SourceError as exc:
                report['failures'] += 1
                report['discovery'].append({'conference': conference.slug, 'error': str(exc)})
                self.stderr.write(str(exc))
                continue
            if options['url']:
                from league.sources import canonical_url
                finished = [game for game in finished if game['box_score_url'] and canonical_url(game['box_score_url']) == canonical_url(options['url'])]
                if not finished:
                    report['failures'] += 1
                    self.stderr.write('Requested URL was not found among finished games in the calendar window.')
            if options['limit']:
                finished = sorted(finished, key=lambda game: (game['date'], game['source_event_id']))[:options['limit']]
            if retry_events is not None:
                selected_events = {event for event, item in retry_events.items() if item['conference'] == conference.slug}
                missing = selected_events - {game['source_event_id'] for game in finished}
                for event in sorted(missing):
                    report['games'].append({**retry_events[event], 'status': 'error', 'phase': 'retry_selection',
                        'error': 'Previously failed event is absent from the current finished calendar window.'})
                    report['failures'] += 1
                finished = [game for game in finished if game['source_event_id'] in selected_events]
            for game in finished:
                item = {'conference': conference.slug, 'event': game['source_event_id'],
                        'url': game['box_score_url'], 'date': game['date'].isoformat()}
                if game['source_event_id'] in schedule_result['quarantined_events']:
                    error = next(error for error in source_errors if error.get('event') == game['source_event_id'])
                    item.update(status='error', phase='schedule_identity', error=error['error'])
                    report['games'].append(item)
                    if options['report']:
                        Path(options['report']).write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
                    continue
                try:
                    game, parsed, prepared = prepare_source_game(game, options, imported_teams=imported_teams,
                        reader=read_game, preparer=prepare_game_logs, recoveries=iter_boxscore_recoveries, trace=item)
                    item['url'] = game['box_score_url']
                    item['phase'] = 'persistence'
                    result = store_game(game, prepared, force=options['force'], dry_run=options['dry_run'])
                    item.update(status='ok', omitted_teams=prepared['omitted_teams'], **result)
                    self.stdout.write(f'{game["date"]} {game["away_team_name"]} at {game["home_team_name"]}: {result["lines"]} lines validated.')
                except SourceError as exc:
                    report['failures'] += 1
                    item.update(status='error', error=str(exc))
                    self.stderr.write(str(exc))
                report['games'].append(item)
                if options['report']:
                    Path(options['report']).write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        if options['report']:
            Path(options['report']).write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        if report['failures']:
            raise CommandError(f'{report["failures"]} sources or games failed validation. Review the report before treating the season as complete.')
        self.stdout.write(f'{len(report["games"])} games checked; {report["failures"]} failures.')
