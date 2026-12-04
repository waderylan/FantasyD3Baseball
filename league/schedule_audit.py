"""Offline calendar replay with independent official school schedule evidence."""
import datetime as dt
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from .sources import SourceError, parse_calendar_json, read_capture


def _host(url):
    return (urlsplit(url).hostname or '').lower().removeprefix('www.')


def _clock(value):
    value = value.lower().replace('.', '').replace(' ', '')
    if value in {'noon', '12noon'}:
        return 12, 0
    match = re.match(r'^(\d{1,2})(?::(\d\d))?(am|pm)', value)
    return ((int(match[1]) % 12) + (12 if match[3] == 'pm' else 0), int(match[2] or '0')) if match else value


def audit_schedules(*, manifest_path, season, sport, conferences=None):
    """Read captures only. Missing school evidence is coverage, not a guessed error."""
    if type(season) is not int or not 1900 <= season <= 2200 or sport not in {'all', 'baseball', 'softball'}:
        raise SourceError('Choose an explicit season from 1900 to 2200 and baseball, softball, or all.')
    path = Path(manifest_path)
    manifest = json.loads(path.read_text(encoding='utf-8'))
    if manifest.get('season') != season:
        raise SourceError('Capture manifest season does not match the requested season.')
    sports = {'baseball', 'softball'} if sport == 'all' else {sport}
    requested = set(conferences or [])
    if requested == {'all'}:
        requested = set()
    available = {feed['conference'] for feed in manifest['discovery'] if feed['sport'] in sports}
    if requested - available:
        raise SourceError(f'No captured feeds for requested conferences: {sorted(requested - available)}.')
    feeds = [feed for feed in manifest['discovery'] if feed['sport'] in sports and (not requested or feed['conference'] in requested)]
    if not feeds:
        raise SourceError('No captured calendar feeds match this scope.')

    def captured(url):
        item = manifest['captures'].get(url)
        if item is None:
            raise SourceError(f'No captured response for {url}. This audit never downloads sources.')
        filename = item['metadata']
        if Path(filename).name != filename:
            raise SourceError('Capture metadata must be in the manifest directory.')
        return read_capture(path.parent / filename)[0]

    start, end = dt.date(season, 1, 1), dt.date(season, 12, 31)
    report = {'schema': 1, 'season': season, 'sport': sport, 'conferences': sorted(requested or available),
              'window': [start.isoformat(), end.isoformat()], 'raw_rows': 0, 'parsed_rows': 0,
              'status_counts': Counter(), 'feeds': [], 'quarantines': [], 'utc_day_crossings': [],
              'neutral_false_rows': 0, 'neutral_unknown_rows': 0, 'paired_id_rows': 0}
    school_index, members, shared = defaultdict(list), {}, defaultdict(list)
    for feed in feeds:
        content = captured(feed['calendar_api_url'])
        errors = []
        games = parse_calendar_json(content, conference_slug=feed['conference'], sport=feed['sport'],
            source_url=feed['calendar_url'], start=start, end=end, errors=errors)
        raw = json.loads(content)
        report['raw_rows'] += len(raw)
        report['parsed_rows'] += len(games)
        report['quarantines'].extend(errors)
        report['status_counts'].update(game['status'] for game in games)
        report['feeds'].append({'conference': feed['conference'], 'sport': feed['sport'], 'source_url': feed['calendar_api_url'],
            'raw_rows': len(raw), 'parsed_rows': len(games), 'errors': len(errors), 'statuses': dict(Counter(game['status'] for game in games))})
        for event in raw:
            if not isinstance(event, dict):
                continue
            identity = f'{feed["conference"]}:{feed["sport"]}:{event.get("id")}'
            report['paired_id_rows'] += bool(event.get('opp_game_id'))
            report['neutral_false_rows'] += event.get('location_indicator') == 'N' and event.get('neutral_hometeam') is False
            report['neutral_unknown_rows'] += event.get('location_indicator') == 'N' and event.get('neutral_hometeam') is None
            if event.get('date_utc') and str(event.get('date'))[:10] != str(event['date_utc'])[:10]:
                report['utc_day_crossings'].append(identity)
            for side, key, reverse in [('school', 'nexus_game_id', False), ('opponent', 'opp_nexus_game_id', True)]:
                team = event.get(side) or {}
                if not isinstance(team, dict):
                    continue
                host = _host(team.get('athletics_website') or '')
                if host and side == 'school':
                    members[(feed['sport'], host)] = team.get('title') or host
                if host and event.get(key):
                    school_index[(host, feed['sport'], str(event[key]))].append((feed, event, reverse))
            result = event.get('result') or {}
            if not isinstance(result, dict):
                continue
            hosts = [_host((event.get(side) or {}).get('athletics_website') or '') for side in ('school', 'opponent')
                     if isinstance(event.get(side), dict)]
            if len(hosts) == 2 and all(hosts) and hosts[0] != hosts[1] and event.get('date_utc') and not event.get('tba') and not event.get('all_day') and result.get('status') in {'W', 'L', 'T'}:
                key = (feed['sport'], event['date_utc'], tuple(sorted(zip(hosts, [str(result.get('team_score')), str(result.get('opponent_score'))]))))
                shared[key].append(identity)

    covered, pages, unlinked = set(), [], []
    for url in manifest['captures']:
        if '/schedule/' not in url:
            continue
        page_sport = 'softball' if '/softball/' in url else 'baseball' if '/baseball/' in url else None
        if page_sport not in sports:
            continue
        soup = BeautifulSoup(captured(url), 'html.parser')
        rows = soup.select('tr.sidearm-schedule-game')
        matches, disagreements, clocks, problems = [], [], 0, []
        for row_number, row in enumerate(rows):
            cells = row.find_all('td', recursive=False)
            box = row.select_one('.sidearm-schedule-game-links-boxscore a[href]')
            number = re.search(r'/boxscore/(\d+)', box['href']) if box else None
            if number is None:
                continue
            candidates = school_index.get((_host(url), page_sport, number[1]), [])
            if not candidates:
                continue
            try:
                date = dt.datetime.strptime(cells[0].get_text(' ', strip=True).split(' (')[0], '%B %d, %Y').date().isoformat()
                time = cells[1].get_text(' ', strip=True)
                result_text = cells[-2].get_text(' ', strip=True)
                score = re.search(r'([WLT]),\s*(\d+)\s*[-\u2013]\s*(\d+)', result_text)
                if score is None:
                    raise ValueError('Linked school game has no independently readable final score.')
            except (ValueError, IndexError) as exc:
                problems.append({'row': row_number, 'error': str(exc)})
                continue
            for feed, event, reverse in candidates:
                result = event.get('result') or {}
                expected = [str(result.get('opponent_score' if reverse else 'team_score')),
                            str(result.get('team_score' if reverse else 'opponent_score'))]
                match = {'event': f'{feed["conference"]}:{page_sport}:{event["id"]}', 'nexus_game_id': number[1],
                    'school_date': date, 'conference_date': event['date'][:10], 'school_time': time,
                    'conference_time': event.get('time') or '', 'conference_timezone': event.get('timezone'),
                    'school_result': result_text, 'conference_school_score': expected,
                    'date_match': date == event['date'][:10], 'score_match': expected == [score[2], score[3]]}
                clocks += _clock(time) != _clock(event.get('time') or '')
                matches.append(match)
                if not match['date_match'] or not match['score_match']:
                    disagreements.append(match)
        if matches or problems:
            covered.add((page_sport, _host(url)))
            pages.append({'url': url, 'school_rows': len(rows), 'linked_rows': len(matches),
                          'date_disagreements': sum(not row['date_match'] for row in matches),
                          'score_disagreements': sum(not row['score_match'] for row in matches),
                          'clock_label_differences': clocks, 'disagreements': disagreements, 'source_errors': problems})
        else:
            unlinked.append({'url': url, 'rows': len(rows), 'reason': 'No exact official host and school box ID links in the selected feeds.'})
    duplicates = [ids for ids in shared.values() if len({identity.split(':')[0] for identity in ids}) > 1]
    report['cross_conference'] = {'exact_shared_fixture_groups': len(duplicates), 'source_rows': sum(map(len, duplicates)), 'examples': duplicates[:6]}
    report['school_comparisons'] = pages
    report['school_coverage'] = {'member_school_sports_observed': len(members), 'compared_school_sports': len(covered),
        'linked_rows': sum(page['linked_rows'] for page in pages), 'unlinked_captures': unlinked,
        'missing_captures': [{'sport': key[0], 'host': key[1], 'school': name} for key, name in sorted(members.items()) if key not in covered]}
    report['failures'] = len(report['quarantines']) + sum(len(page['disagreements']) + len(page['source_errors']) for page in pages)
    report['status'] = 'needs_review' if report['failures'] else 'passed'
    report['limitations'] = ['Missing school captures remain unverified coverage; no source is downloaded by this audit.',
        'Clock-label differences may reflect time zones or start-time edits and are not classified as errors.',
        'Neutral rows without a home designation retain publisher ordering; cross-conference snapshots retain both source records.']
    return report
