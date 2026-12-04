"""Capture and replay complete source seasons without changing catalog rows."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from django.core.management.base import BaseCommand, CommandError
from django.core.serializers.json import DjangoJSONEncoder

from league.ingestion import TeamIdentityConflict, discover_games, prepare_game_logs, selected_conferences
from league.management.commands.scrape_stats import read_game
from league.models import ConferenceMembership, Player, RealTeam
from league.published_totals import compare_published_totals
from league.source_recovery import recover_boxscore
from league.sources import SourceError, calendar_api_url, canonical_url, read_capture


def encode(value):
    return json.dumps(value, cls=DjangoJSONEncoder, sort_keys=True)


def audit_fingerprint(season, sports, *, no_recovery=False):
    """Code and catalog changes invalidate completed replay checkpoints."""
    digest = hashlib.sha256(encode({'season': season, 'sports': sports, 'no_recovery': no_recovery}).encode())
    root = Path(__file__).resolve().parents[2]
    for path in sorted(root.rglob('*.py')):
        if not path.name.startswith('test') and 'migrations' not in path.parts:
            digest.update(str(path.relative_to(root)).encode())
            digest.update(path.read_bytes())
    players = Player.objects.filter(season=season, real_team__sport__in=sports).order_by('pk').values(
        'id', 'real_team_id', 'first_name', 'last_name', 'season', 'source_id', 'source_url')
    digest.update(encode(list(players)).encode())
    memberships = ConferenceMembership.objects.filter(season=season, sport__in=sports).order_by('pk').values(
        'conference_id', 'team_id', 'sport', 'season', 'team__name', 'team__abbreviation', 'team__aliases', 'team__roster_url')
    digest.update(encode(list(memberships)).encode())
    # Opponents without memberships still participate in school identity and
    # alias resolution; their changes can invalidate a previously accepted box.
    teams = RealTeam.objects.filter(sport__in=sports).order_by('pk').values(
        'id', 'sport', 'name', 'abbreviation', 'aliases', 'roster_url')
    digest.update(encode(list(teams)).encode())
    return digest.hexdigest()


class Ledger:
    def __init__(self, path, fingerprint, *, restart=False, retry_errors=False):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fingerprint = fingerprint
        self.retry_errors = retry_errors
        self.latest = {}
        if self.path.exists() and not restart:
            lines = self.path.read_text(encoding='utf-8').splitlines()
            for index, line in enumerate(lines):
                try:
                    row = json.loads(line)
                except json.JSONDecodeError as exc:
                    if index == len(lines) - 1:
                        # Remove only the interrupted partial append. Earlier
                        # corruption cannot be mistaken for a valid checkpoint.
                        self.path.write_text('\n'.join(lines[:index]) + '\n', encoding='utf-8')
                        break
                    raise SourceError(f'Corrupt audit ledger line {index + 1}.') from exc
                if row.get('fingerprint') == fingerprint:
                    self.latest[row['key']] = row

    def completed(self, key):
        row = self.latest.get(key)
        return bool(row and not (self.retry_errors and row.get('status') == 'error'))

    def append(self, row):
        row = {**row, 'fingerprint': self.fingerprint, 'observed_at': dt.datetime.now(dt.timezone.utc).isoformat()}
        with self.path.open('a', encoding='utf-8') as stream:
            stream.write(encode(row) + '\n')
            stream.flush()
            os.fsync(stream.fileno())
        self.latest[row['key']] = row
        return row


def source_capture(url, cache_dir):
    if not url:
        return None
    index = Path(cache_dir) / ('url-' + hashlib.sha256(canonical_url(url).encode()).hexdigest() + '.index.json')
    if not index.exists():
        return None
    pointer = json.loads(index.read_text(encoding='utf-8'))
    filename = pointer['metadata']
    if Path(filename).name != filename:
        raise SourceError('Invalid source cache metadata path.')
    _, metadata = read_capture(index.parent / filename)
    requested = canonical_url(url)
    if pointer.get('requested_url', requested) != requested:
        raise SourceError('Source cache index does not identify the requested URL.')
    final = canonical_url(metadata['url'])
    if pointer.get('final_url'):
        if canonical_url(pointer['final_url']) != final:
            raise SourceError('Source cache metadata differs from its recorded redirect destination.')
    elif final not in {requested, urlsplit(requested)._replace(scheme='https').geturl()}:
        raise SourceError('Legacy source cache identity differs from the requested URL.')
    return {'requested_url': canonical_url(url), 'metadata': pointer['metadata'], 'url': metadata['url'],
            'sha256': metadata['sha256'], 'file': metadata['file'], 'fetched_at': metadata['fetched_at'],
            'content_type': metadata['content_type']}


def can_resume(ledger, key, game, cache_dir, *, no_recovery=False):
    if not ledger.completed(key):
        return False
    previous = ledger.latest[key]
    if previous.get('context_hash') != hashlib.sha256(encode(game).encode()).hexdigest():
        return False
    captures = [(game['box_score_url'], previous.get('original_capture') if previous.get('recovered_url') else previous.get('capture'))]
    if previous.get('recovered_url'):
        if no_recovery:
            return False
        captures.append((previous['recovered_url'], previous.get('capture')))
        dependencies = previous.get('recovery_captures') or []
        expected_urls = {item['schedule_url'] for item in previous.get('recovery', []) if item.get('schedule_url')}
        if not expected_urls or {item.get('requested_url') for item in dependencies} != expected_urls:
            return False
        captures.extend((item['requested_url'], item) for item in dependencies)
    try:
        for url, expected in captures:
            actual = source_capture(url, cache_dir)
            if bool(actual) != bool(expected):
                return False
            if actual and any(actual[field] != expected[field] for field in ('sha256', 'url')):
                return False
    except (SourceError, OSError, KeyError, ValueError):
        return False
    return True


def summarize(ledger, *, season, sports, conferences):
    rows = [row for row in ledger.latest.values() if row.get('conference') in conferences and row.get('sport') in sports]
    feeds = [row for row in rows if row['kind'] == 'feed']
    active = {(feed['conference'], feed['sport'], event) for feed in feeds
              if feed['status'] == 'ok' for event in feed.get('final_event_ids', [])}
    games = [row for row in rows if row['kind'] == 'game' and (row['conference'], row['sport'], row['event']) in active]
    expected = sum(row.get('finished', 0) for row in feeds)
    return {'schema': 1, 'season': season, 'sports': sports, 'conferences': conferences,
            'fingerprint': ledger.fingerprint, 'ledger': str(ledger.path),
            'attempted': len(games), 'parsed': sum(row.get('parsed', False) for row in games),
            'discovered_final_contexts': expected, 'all_discovered_finals_attempted': not any(row['status'] == 'error' for row in feeds) and len(games) == expected,
            'calendar_scores_validated': sum(row.get('calendar_scores_validated', False) for row in games),
            'independent_totals_validated': sum(row.get('independent_totals_validated', False) for row in games),
            'identity_validated': sum(row.get('identity_validated', False) for row in games),
            'rejected': sum(row['status'] == 'error' for row in games),
            'calendar_errors': sum(len(row.get('source_errors', [])) for row in feeds),
            'feed_failures': sum(row['status'] == 'error' for row in feeds),
            'distinct_box_urls': len({row['source_url'] for row in games if row.get('source_url')}),
            'prepared_lines': sum(row.get('prepared_lines', 0) for row in games),
            'discovery': feeds, 'outcomes': games}


class Command(BaseCommand):
    help = 'Read-only full-season source audit with resumable JSONL checkpoints and captured public responses.'

    def add_arguments(self, parser):
        parser.add_argument('--conference', action='append')
        parser.add_argument('--season', type=int, required=True)
        parser.add_argument('--sport', choices=['baseball', 'softball', 'all'], default='all')
        parser.add_argument('--capture-dir', required=True)
        parser.add_argument('--report', required=True)
        parser.add_argument('--ledger', help='Append-only checkpoint path; defaults to REPORT.events.jsonl.')
        parser.add_argument('--restart', action='store_true', help='Recheck all contexts while retaining earlier ledger entries.')
        parser.add_argument('--retry-errors', action='store_true')
        parser.add_argument('--refresh', action='store_true')
        parser.add_argument('--no-recovery', action='store_true')

    def handle(self, *args, **options):
        season = options['season']
        if not 1900 <= season <= 2200:
            raise CommandError('Season must be between 1900 and 2200.')
        sports = ['baseball', 'softball'] if options['sport'] == 'all' else [options['sport']]
        try:
            conferences = selected_conferences(options['conference'])
            ledger = Ledger(options['ledger'] or options['report'] + '.events.jsonl', audit_fingerprint(season, sports, no_recovery=options['no_recovery']),
                            restart=options['restart'], retry_errors=options['retry_errors'])
        except SourceError as exc:
            raise CommandError(str(exc)) from exc
        selected = [conference.slug for conference in conferences]
        report_path = Path(options['report'])
        report_path.parent.mkdir(parents=True, exist_ok=True)

        def checkpoint():
            report = summarize(ledger, season=season, sports=sports, conferences=selected)
            report['capture_dir'] = str(Path(options['capture_dir']).resolve())
            temporary = report_path.with_suffix(report_path.suffix + '.tmp')
            temporary.write_text(encode(report) + '\n', encoding='utf-8')
            temporary.replace(report_path)
            return report

        for conference in conferences:
            for sport in sports:
                feed = {'kind': 'feed', 'key': f'{season}:{conference.slug}:{sport}',
                        'conference': conference.slug, 'sport': sport, 'source_errors': []}
                try:
                    games = discover_games(conference, sport=sport, start=dt.date(season, 1, 1), end=dt.date(season, 12, 31),
                                           capture_dir=options['capture_dir'], refresh=options['refresh'], source_errors=feed['source_errors'])
                    finished = [game for game in games if game['status'] == 'FINAL']
                    feed.update(status='ok', scheduled=len(games), finished=len(finished),
                                final_event_ids=[game['source_event_id'] for game in finished],
                                with_boxscore=sum(bool(game['box_score_url']) for game in finished),
                                duplicate_events=sum(len(game.get('duplicate_source_event_ids', [])) for game in games))
                    page_url = conference.softball_calendar_url if sport == 'softball' else conference.calendar_url
                    feed['calendar_capture'] = source_capture(page_url, options['capture_dir'])
                    if feed['calendar_capture']:
                        page, metadata = read_capture(Path(options['capture_dir']) / feed['calendar_capture']['metadata'])
                        api_url = calendar_api_url(page, calendar_url=page_url, start=dt.date(season, 1, 1), end=dt.date(season, 12, 31))
                        feed['api_capture'] = source_capture(api_url, options['capture_dir'])
                except Exception as exc:
                    feed.update(status='error', error=str(exc), error_class=type(exc).__name__)
                    ledger.append(feed)
                    checkpoint()
                    continue
                ledger.append(feed)
                checkpoint()
                imported = set(ConferenceMembership.objects.filter(conference=conference, season=season, sport=sport).values_list('team_id', flat=True))
                for game in sorted(finished, key=lambda game: (game['date'], game['source_event_id'])):
                    key = f'{season}:{game["source_event_id"]}'
                    if not options['refresh'] and can_resume(ledger, key, game, options['capture_dir'], no_recovery=options['no_recovery']):
                        continue
                    row = {'kind': 'game', 'key': key, 'conference': conference.slug, 'sport': sport,
                           'event': game['source_event_id'], 'source_url': game['box_score_url'], 'game': game,
                           'context_hash': hashlib.sha256(encode(game).encode()).hexdigest(),
                           'parsed': False, 'calendar_scores_validated': False, 'identity_validated': False}

                    def phase(value):
                        row['phase'] = value
                        if value == 'calendar_scores':
                            row['parsed'] = True

                    source_options = {**options, 'sport': sport}
                    bodies = []
                    try:
                        try:
                            parsed = read_game(game, source_options, phase=phase, content_sink=bodies.append)
                        except TeamIdentityConflict:
                            raise
                        except SourceError as original:
                            if options['no_recovery']:
                                raise
                            row.update(original_error=str(original), original_phase=row.get('phase'))
                            phase('recovery')
                            recovery = recover_boxscore(game, capture_dir=options['capture_dir'], refresh=options['refresh'])
                            if not recovery:
                                raise original
                            row.update(recovery=recovery['provenance'], recovered_url=recovery['box_score_url'])
                            game = {**game, 'box_score_url': recovery['box_score_url']}
                            parsed = read_game(game, source_options, phase=phase, content_sink=bodies.append)
                        row['calendar_scores_validated'] = True
                        row['published_totals'] = parsed['totals']
                        row['parsed_rows'] = {kind: sum(len(records) for records in parsed[kind].values()) for kind in ('hitting', 'pitching')}
                        phase('independent_totals')
                        row['independent_published_totals'] = compare_published_totals(bodies[-1], parsed)
                        row['independent_totals_validated'] = True
                        phase('roster_identity')
                        prepared = prepare_game_logs(parsed, game_date=game['date'], sport=sport, imported_teams=imported,
                                                     team_sources={game[side + '_team_name']: game.get(side + '_source') or {} for side in ('away', 'home')})
                        row.update(status='ok', identity_validated=True, omitted_teams=prepared['omitted_teams'],
                                   prepared_lines=sum(len(prepared[kind]) for kind in ('hitting', 'pitching')))
                    except Exception as exc:
                        row.update(status='error', error=str(exc), error_class=type(exc).__name__)
                        if str(exc).startswith('Unmatched players; game not imported: '):
                            row['unmatched_players'] = str(exc).split(': ', 1)[1].split('; ')
                    if bodies:
                        sample = bodies[-1].lstrip()
                        row['body_format'] = 'pdf' if sample.startswith(b'%PDF') else 'html' if b'<' in sample[:1000] else 'other'
                    try:
                        row['capture'] = source_capture(game['box_score_url'], options['capture_dir'])
                        if row.get('recovered_url'):
                            row['original_capture'] = source_capture(row['source_url'], options['capture_dir'])
                            row['recovery_captures'] = []
                            for evidence in row['recovery']:
                                schedule = source_capture(evidence['schedule_url'], options['capture_dir'])
                                if schedule is None:
                                    raise SourceError('Recovered box score has no captured school schedule authorization.')
                                row['recovery_captures'].append(schedule)
                    except (SourceError, OSError, KeyError, json.JSONDecodeError) as exc:
                        row.update(status='error', capture_error=str(exc))
                    ledger.append(row)
                    self.stdout.write(f'{conference.slug} {sport} {row["event"]}: {row["status"]}', ending='\n')
                    if len(ledger.latest) % 20 == 0:
                        checkpoint()
                checkpoint()
        report = checkpoint()
        self.stdout.write(f'{report["attempted"]} attempted; {report["parsed"]} parsed; {report["identity_validated"]} identities validated; {report["rejected"]} rejected.')
        if report['rejected'] or report['calendar_errors'] or report['feed_failures']:
            raise CommandError('Source audit completed with reported failures.')
