"""Offline calendar replay with independent official school schedule evidence."""
import datetime as dt
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlsplit

from bs4 import BeautifulSoup, SoupStrainer

from .sources import SourceError, canonical_url, normalize_name, parse_calendar_json, read_capture


# Official school schedule redirects captured in school_schedule2026. A generic
# Gameday redirect does not establish a school identity and is not accepted.
SCHOOL_REDIRECT_HOSTS = {
    'athletics.sjfc.edu': {'sjfathletics.com'},
    'ucpioneers.com': {'uticapioneers.com'},
    'uscgasports.com': {'coastguardathletics.com'},
}


def _host(url):
    return (urlsplit(url).hostname or '').lower().removeprefix('www.')


def _clock(value):
    value = value.lower().replace('.', '').replace(' ', '')
    if value in {'noon', '12noon'}:
        return 12, 0
    match = re.match(r'^(\d{1,2})(?::(\d\d))?(am|pm)', value)
    return ((int(match[1]) % 12) + (12 if match[3] == 'pm' else 0), int(match[2] or '0')) if match else value


def _cached_school_pages(directories, season, sports):
    """Discover school captures by their recorded URLs, without invoking fetch."""
    pages, problems = {}, []
    for directory in directories:
        root = Path(directory)
        if not root.is_dir():
            raise SourceError(f'School capture directory does not exist: {root}.')
        indexes = [(index, None) for index in sorted(root.glob('url-*.index.json'))]
        fixture_manifest = root / 'manifest.json'
        if not indexes and fixture_manifest.exists():
            fixture = json.loads(fixture_manifest.read_text(encoding='utf-8'))
            if not isinstance(fixture, dict) or not isinstance(fixture.get('captures'), dict):
                raise SourceError('School capture manifest needs a captures mapping.')
            indexes = [(fixture_manifest, {'requested_url': url, **item}) for url, item in fixture.get('captures', {}).items()]
        for index, fixture_pointer in indexes:
            try:
                pointer = fixture_pointer or json.loads(index.read_text(encoding='utf-8'))
                filename = pointer['metadata']
                if Path(filename).name != filename:
                    raise SourceError('Cache metadata must remain in the capture directory.')
                url = pointer.get('requested_url')
                if url and not re.search(r'/sports/(?:baseball|softball)/schedule/' + str(season) + r'(?:[/?#]|$)', url):
                    continue
                metadata = json.loads((root / filename).read_text(encoding='utf-8'))
                url = canonical_url(url or metadata['url'])
                match = re.search(r'/sports/(baseball|softball)/schedule/' + str(season) + r'(?:[/?#]|$)', url)
                if not match or match[1] not in sports:
                    continue
                if fixture_pointer is None and pointer.get('requested_url') and index.name != 'url-' + hashlib.sha256(url.encode()).hexdigest() + '.index.json':
                    raise SourceError('Cache index does not match its requested school URL.')
                if pointer.get('final_url') and canonical_url(metadata['url']) != canonical_url(pointer['final_url']):
                    raise SourceError('Cache metadata differs from the recorded redirect destination.')
                item = {'url': url, 'sport': match[1], 'path': root / filename, 'metadata': metadata}
                old = pages.get(url)
                if old is None or metadata.get('fetched_at', '') > old['metadata'].get('fetched_at', ''):
                    pages[url] = item
            except (OSError, ValueError, KeyError, TypeError) as exc:
                problems.append({'index': index.name, 'error': str(exc)})
    return pages, problems


def audit_schedules(*, manifest_path, season, sport, conferences=None, capture_dirs=None):
    """Read captures only. Missing school evidence is coverage, not a guessed error."""
    if type(season) is not int or not 1900 <= season <= 2200 or sport not in {'all', 'baseball', 'softball'}:
        raise SourceError('Choose an explicit season from 1900 to 2200 and baseball, softball, or all.')
    if capture_dirs is None:
        bundled = Path(__file__).parent / 'source_fixtures' / 'school_schedule2026'
        capture_dirs = [bundled] if bundled.is_dir() else []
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
    member_aliases, member_feeds = defaultdict(set), defaultdict(set)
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
                    member_feeds[(feed['sport'], host)].add(feed['conference'])
                    member_aliases[(feed['sport'], host)].update(normalize_name(team.get(field) or '') for field in
                        ('title', 'short_display', 'schedule_display', 'abbreviation'))
                    from .catalog_sources import CONFERENCES, conference_teams, school_aliases
                    if feed['conference'] in CONFERENCES:
                        for name, abbreviation, domain in conference_teams(feed['conference'], feed['sport']):
                            if _host('https://' + domain) == host:
                                names = [name, *school_aliases(name, abbreviation)]
                                if feed['conference'] == 'wiac':
                                    names += [re.sub(r'^UW[ -]+', 'University of Wisconsin-', name)]
                                member_aliases[(feed['sport'], host)].update(normalize_name(value) for value in names)
                    if host == 'tcnjathletics.com':
                        member_aliases[(feed['sport'], host)].add(normalize_name('The College of New Jersey'))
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

    candidates = {}
    for url, capture in manifest['captures'].items():
        if '/schedule/' not in url:
            continue
        page_sport = 'softball' if '/softball/' in url else 'baseball' if '/baseball/' in url else None
        if page_sport not in sports:
            continue
        candidates[url] = {'url': url, 'sport': page_sport, 'path': path.parent / capture['metadata']}
    cached, cache_problems = _cached_school_pages(capture_dirs or [], season, sports)
    candidates.update(cached)
    # Prefer one current capture for a school/sport instead of counting HTTP,
    # HTTPS, www, and separate worker copies as independent school evidence.
    selected = {}
    for url, item in sorted(candidates.items()):
        key = item['sport'], _host(url)
        if key not in members:
            continue
        metadata = item.get('metadata') or json.loads(item['path'].read_text(encoding='utf-8'))
        item['metadata'] = metadata
        old = selected.get(key)
        if old is None or metadata.get('fetched_at', '') > old['metadata'].get('fetched_at', ''):
            selected[key] = item
    covered, pages, unlinked, unsupported, rejected = set(), [], [], [], []
    compared_links = Counter()
    for (page_sport, host), item in sorted(selected.items()):
        url, metadata = item['url'], item['metadata']
        try:
            content, verified = read_capture(item['path'])
            if _host(verified['url']) not in {host, *SCHOOL_REDIRECT_HOSTS.get(host, set())}:
                raise SourceError('Capture redirected to an unverified school host.')
        except (SourceError, OSError, ValueError, KeyError) as exc:
            rejected.append({'url': url, 'error': str(exc)})
            continue
        soup = BeautifulSoup(content, 'html.parser', parse_only=SoupStrainer(['title', 'h1', 'tr']))
        primary = [tag.get_text(' ', strip=True) for tag in soup.select('title,h1')]
        headings = ' '.join(primary)
        if not any(all(re.search(pattern, heading, re.I) for pattern in
                (r'\b' + str(season) + r'\b', r'\b' + page_sport + r'\b', r'\bschedule\b')) for heading in primary):
            rejected.append({'url': url, 'error': 'School page does not explicitly identify the requested season and sport.'})
            continue
        if not any(len(name) >= 4 and name in normalize_name(headings) for name in member_aliases[(page_sport, host)]):
            rejected.append({'url': url, 'error': 'School page heading does not identify the registered school.'})
            continue
        rows = soup.select('tr.sidearm-schedule-game')
        if not rows:
            unsupported.append({'url': url, 'reason': 'No supported school schedule grid rows; season, sport, and school headings were verified.'})
            continue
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
                compared_links[(feed['conference'], page_sport)] += 1
                if not match['date_match'] or not match['score_match']:
                    disagreements.append(match)
        if matches or problems:
            covered.add((page_sport, host))
            pages.append({'url': url, 'school_rows': len(rows), 'linked_rows': len(matches),
                          'school': members[(page_sport, host)], 'sport': page_sport,
                          'conferences': sorted(member_feeds[(page_sport, host)]),
                          'capture_sha256': metadata['sha256'], 'captured_at': metadata.get('fetched_at'), 'final_url': metadata['url'],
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
        'cache_errors': cache_problems, 'unsupported_captures': unsupported, 'rejected_captures': rejected,
        'candidate_school_sports': len(selected),
        'feeds': [{'conference': feed['conference'], 'sport': feed['sport'],
                   'linked_rows': compared_links[(feed['conference'], feed['sport'])],
                   'compared_schools': sum((feed['sport'], host) in covered for (sport_key, host), conferences_for_school in member_feeds.items()
                        if sport_key == feed['sport'] and feed['conference'] in conferences_for_school)} for feed in feeds],
        'missing_captures': [{'sport': key[0], 'host': key[1], 'school': name} for key, name in sorted(members.items()) if key not in covered]}
    report['failures'] = len(report['quarantines']) + len(rejected) + len(cache_problems) + sum(len(page['disagreements']) + len(page['source_errors']) for page in pages)
    disagreements = [item for page in pages for item in page['disagreements']]
    report['comparison_summary'] = {'disagreement_comparisons': len(disagreements),
        'unique_source_events': len({item['event'] for item in disagreements}),
        'date_disagreements': sum(not item['date_match'] for item in disagreements),
        'score_disagreements': sum(not item['score_match'] for item in disagreements)}
    report['school_coverage']['status'] = 'complete' if len(covered) == len(members) else 'partial'
    report['school_coverage']['feed_coverage_status'] = 'complete' if all(feed['compared_schools'] for feed in report['school_coverage']['feeds']) else 'partial'
    report['status'] = 'needs_review' if report['failures'] else 'passed'
    report['limitations'] = ['Missing school captures remain unverified coverage; no source is downloaded by this audit.',
        'Clock-label differences may reflect time zones or start-time edits and are not classified as errors.',
        'Neutral rows without a home designation retain publisher ordering; cross-conference snapshots retain both source records.']
    return report
