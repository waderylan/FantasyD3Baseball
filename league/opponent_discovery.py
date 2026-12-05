"""Read-only opponent discovery from explicit annual school and conference schedules."""
import datetime as dt
import hashlib
import json
import re
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from .sources import SourceError, canonical_url, fetch_source, normalize_name, school_source_hosts


def _host(url):
    return (urlsplit(url).hostname or '').lower().removeprefix('www.')


def schedule_urls(team, season):
    """Try the configured publisher's season route before alternative layouts."""
    if not team.roster_url:
        return []
    source = urlsplit(canonical_url(team.roster_url))
    origin = f'{source.scheme}://{source.netloc}'
    short = 'bsb' if team.sport == 'baseball' else 'sball'
    sidearm = f'{origin}/sports/{team.sport}/schedule/{season}'
    presto = f'{origin}/sports/{short}/{season - 1}-{str(season)[-2:]}/schedule'
    inferred = re.sub(r'/roster(?:/\d{4})?/?$', f'/schedule/{season}', team.roster_url)
    if re.search(r'/sports/(?:bsb|sball)/', team.roster_url):
        inferred = presto
        routes = [presto, sidearm]
    else:
        routes = [inferred, sidearm, presto]
    return list(dict.fromkeys(url for url in routes if '/schedule' in url))


def parse_school_schedule(content, *, source_url, season, sport, school_names):
    """Require the requested school/year/sport before inspecting schedule rows."""
    soup = BeautifulSoup(content, 'html.parser')
    from .presto_calendar import _heading
    _heading(soup, season=season, sport=sport, kind='schedule')
    headings = [tag.get_text(' ', strip=True) for tag in soup.select('title, h1')]
    names = [normalize_name(name) for name in school_names if name]
    valid = []
    for heading in headings:
        if not re.search(rf'\b{sport}\b', heading, re.I) or 'schedule' not in heading.lower():
            continue
        identity = normalize_name(heading)
        if any(name in identity for name in names):
            valid.append(heading)
    if not valid:
        raise SourceError('Schedule heading does not establish the requested school, season, and sport.')
    rows = soup.select('.sidearm-schedule-game')
    layout = 'sidearm'
    if not rows:
        rows = soup.select('table.schedule tbody tr, .schedule-list .event, .schedule-content tbody tr, .schedule .event-row, .event-row[data-event-id]')
        layout = 'presto'
    opponents = []
    for index, row in enumerate(rows):
        name = row.select_one('.sidearm-schedule-game-opponent-name, .opponent-name, td.opponent, .opponent, .event-opponent-name')
        if not name:
            continue
        label = name.get_text(' ', strip=True)
        label = re.sub(r'^(?:at|vs\.?|versus)\s+', '', label, flags=re.I).strip(' *@#')
        if not label or normalize_name(label) in {'tba', 'tbd', 'opponent', 'bye'}:
            continue
        link = name.select_one('a[href]')
        athletics_url = ''
        if link:
            candidate = urljoin(source_url, link['href'])
            # A publisher's internal statistics link is not an athletics origin.
            if _host(candidate) != _host(source_url) and urlsplit(candidate).scheme in {'http', 'https'}:
                athletics_url = canonical_url(candidate)
        box = row.select_one('.sidearm-schedule-game-links-boxscore a[href]')
        if not box:
            box = next((a for a in row.select('a[href]') if 'box score' in a.get_text(' ', strip=True).lower() or 'boxscore' in a['href'].lower()), None)
        date = row.select_one('.sidearm-schedule-game-opponent-date, .date, time')
        opponents.append({'label': label, 'athletics_url': athletics_url,
                          'box_score_url': canonical_url(urljoin(source_url, box['href'])) if box else '',
                          'date_label': date.get_text(' ', strip=True) if date else '',
                          'source_event_id': row.get('data-game-id') or row.get('data-event-id', ''), 'row': index + 1})
    if not opponents:
        raise SourceError('No supported opponent rows found; schedule coverage is unresolved.')
    # Responsive copies are not extra appearances. Genuine doubleheaders retain row/event IDs.
    unique = {}
    for row in opponents:
        key = (row['source_event_id'] or row['row'], row['label'], row['box_score_url'])
        unique.setdefault(key, row)
    return {'layout': layout, 'heading': valid[0], 'opponents': list(unique.values())}


def cached_fetch(url, *, capture_dir, offline=False, refresh=False, expected_hosts=None):
    """Offline mode checks the exact URL cache before calling the shared verifier."""
    if offline:
        index = Path(capture_dir) / ('url-' + hashlib.sha256(canonical_url(url).encode()).hexdigest() + '.index.json')
        if not index.is_file():
            raise SourceError(f'No captured response for {url}; offline mode blocks network requests.')
    return fetch_source(url, capture_dir=capture_dir, refresh=refresh and not offline, expected_hosts=expected_hosts)


def _crawl_school(item, *, season, capture_dir, offline, refresh):
    team, conference = item
    result = {'kind': 'school', 'team_id': team.pk, 'team': team.name, 'sport': team.sport,
              'conference': conference, 'attempts': [], 'status': 'error', 'opponents': []}
    names = [team.name, team.abbreviation, *team.aliases]
    from .catalog_sources import SOURCE_HOST_ALIASES
    names.extend(SOURCE_HOST_ALIASES.get(_host(team.roster_url), []))
    # Formal registry names often include a suffix omitted by athletics titles.
    for name in list(names):
        short = re.sub(r'\b(?:University|College|Institute|Polytechnic|of|the|SUNY)\b', ' ', name, flags=re.I)
        short = ' '.join(short.split())
        if len(short) >= 4:
            names.append(short)
    urls = schedule_urls(team, season)
    if not urls:
        result['error'] = 'No official school roster URL is configured.'
    for url in urls:
        try:
            content = cached_fetch(url, capture_dir=capture_dir, offline=offline, refresh=refresh,
                                   expected_hosts=school_source_hosts(team.roster_url))
            parsed = parse_school_schedule(content, source_url=url, season=season, sport=team.sport, school_names=names)
            result.update(parsed, status='ok', source_url=url, sha256=hashlib.sha256(content).hexdigest())
            result['attempts'].append({'url': url, 'status': 'ok'})
            break
        except (SourceError, OSError, ValueError, KeyError) as exc:
            result['attempts'].append({'url': url, 'status': 'error', 'error': str(exc)})
            result['error'] = str(exc)
    if result['status'] == 'ok':
        result.pop('error', None)
    return result


def opponent_label(value):
    """Remove published rank/game decorations while preserving campus qualifiers."""
    value = ' '.join(str(value).split())
    rank = r'(?:(?:no\.?\s*|#)\d+(?:\s*/\s*(?:(?:no\.?)\s*|#)?\d+)*|\(?RV\)?)'
    value = re.sub(r'^' + rank + r'\s*[:.\-]?\s*', '', value, flags=re.I)
    value = re.sub(r'\s*\((?:DH|doubleheader|game\s*\d+|DH\s*game\s*\d+)\)\s*$', '', value, flags=re.I)
    return value.strip()


def _matchup_label(value):
    return bool(re.search(r'\b(?:vs\.?|versus|winner|loser)\b', value, re.I))


def _candidates(sources, teams, annual_ids):
    by_name, by_host = defaultdict(set), defaultdict(set)
    for team in teams:
        for value in [team.name, team.abbreviation, *team.aliases]:
            by_name[(team.sport, normalize_name(opponent_label(value)))].add(team.pk)
        if team.roster_url:
            for host in school_source_hosts(team.roster_url):
                by_host[(team.sport, host)].add(team.pk)
    groups = {}
    for source in sources:
        for row in source['opponents']:
            sport, label = source['sport'], row['label']
            clean_label = opponent_label(label)
            matchup = _matchup_label(label)
            named = by_name[(sport, normalize_name(clean_label))]
            hosted = by_host[(sport, _host(row.get('athletics_url', '')))] if row.get('athletics_url') else set()
            conflicts = bool(named and hosted and named != hosted) or matchup
            matched = hosted or named
            if len(matched) == 1 and not conflicts:
                team_id = next(iter(matched))
                status = 'annual_program' if team_id in annual_ids else 'existing_external_program'
                key = (sport, 'team', team_id)
            else:
                team_id = None
                status = 'ambiguous' if matched or conflicts else 'unverified_candidate'
                if matchup:
                    key = (sport, 'matchup', normalize_name(label), _host(row.get('athletics_url', '')))
                else:
                    key = (sport, 'host', _host(row['athletics_url'])) if row.get('athletics_url') and not conflicts else (sport, 'name', normalize_name(clean_label))
            group = groups.setdefault(key, {'sport': sport, 'status': status, 'team_id': team_id, 'labels': set(),
                                            'athletics_urls': set(), 'appearances': 0, 'school_ids': set(), 'evidence': []})
            if status == 'ambiguous':
                group['status'] = 'ambiguous'
            group['labels'].add(label)
            if row.get('athletics_url'):
                group['athletics_urls'].add(row['athletics_url'])
            group['appearances'] += 1
            if source.get('team_id'):
                group['school_ids'].add(source['team_id'])
            group['evidence'].append({'source_url': source.get('source_url', ''), 'source_sha256': source.get('sha256', ''),
                                      'source_kind': source['kind'] if 'kind' in source else '', 'source_team_id': source.get('team_id'),
                                      'conference': source['conference'], 'label': label, **row})
    output = []
    for group in groups.values():
        group['labels'] = sorted(group['labels'])
        group['athletics_urls'] = sorted(group['athletics_urls'])
        group['source_programs'] = len(group.pop('school_ids'))
        output.append(group)
    return sorted(output, key=lambda item: (-item['source_programs'], -item['appearances'], item['sport'], item['labels']))


def discover_schedule_opponents(*, season, sport='all', conferences=None, team_ids=None, limit=None,
                                workers=4, capture_dir, offline=False, refresh=False, include_conferences=True):
    """Fetch public sources and return candidates. Never create or update catalog rows."""
    from .models import ConferenceMembership, RealTeam
    from .sources import calendar_api_url, parse_calendar_json
    if type(season) is not int or not 1900 <= season <= 2200 or sport not in {'all', 'baseball', 'softball'}:
        raise SourceError('Choose an explicit valid season and sport.')
    if not 1 <= workers <= 4 or (limit is not None and limit < 1):
        raise SourceError('Workers must be 1–4 and limit must be positive.')
    if offline and refresh:
        raise SourceError('--offline and --refresh cannot be combined.')
    memberships = ConferenceMembership.objects.filter(season=season, conference__is_sample=False).select_related('team__conference', 'conference').order_by('team_id')
    if sport != 'all':
        memberships = memberships.filter(sport=sport)
    if conferences and conferences != ['all']:
        memberships = memberships.filter(conference__slug__in=conferences)
    if team_ids:
        memberships = memberships.filter(team_id__in=team_ids)
    rows = [row for row in memberships if row.sport == row.team.sport and not (row.team.conference_id and row.team.conference.is_sample)]
    if not rows:
        raise SourceError('No verified annual programs match this scope.')
    requested_count = len(rows)
    selected = rows[:limit] if limit else rows
    crawl = lambda item: _crawl_school(item, season=season, capture_dir=capture_dir, offline=offline, refresh=refresh)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        sources = list(pool.map(crawl, [(row.team, row.conference.slug) for row in selected]))
    if include_conferences:
        scopes = {(row.conference_id, row.sport): row.conference for row in selected}
        for (_, selected_sport), conference in sorted(scopes.items()):
            url = conference.softball_calendar_url if selected_sport == 'softball' else conference.calendar_url
            source = {'kind': 'conference', 'conference': conference.slug, 'sport': selected_sport,
                      'source_url': url, 'opponents': [], 'status': 'error'}
            try:
                if conference.adapter == 'presto':
                    from .presto_calendar import calendar_url as presto_url, parse_presto_calendar
                    if not url:
                        raise SourceError('No conference calendar source is configured.')
                    url = presto_url(url, season)
                    source['source_url'] = url
                    body = cached_fetch(url, capture_dir=capture_dir, offline=offline, refresh=refresh)
                    errors = []
                    games = parse_presto_calendar(body, conference_slug=conference.slug, source_url=url,
                        sport=selected_sport, start=dt.date(season, 1, 1), end=dt.date(season, 12, 31), errors=errors)
                    source.update(status='partial' if errors else 'ok', parser_errors=errors, sha256=hashlib.sha256(body).hexdigest())
                    for game in games:
                        for side in ('away', 'home'):
                            source['opponents'].append({'label': game[side + '_team_name'], 'athletics_url': '',
                                'date_label': game['date'].isoformat(), 'box_score_url': game.get('box_score_url', ''),
                                'source_event_id': game['source_event_id']})
                    if not games:
                        source.update(status='error', error='No calendar games found; coverage is unresolved.')
                    sources.append(source)
                    continue
                if conference.adapter not in {'sidearm', 'presto'} or not url:
                    raise SourceError('No supported conference calendar source is configured.')
                start, end = dt.date(season, 1, 1), dt.date(season, 12, 31)
                errors = []
                if conference.adapter == 'presto':
                    from .presto_calendar import calendar_url, parse_presto_calendar
                    url = calendar_url(url, season)
                    source['source_url'] = url
                    api = url
                    body = cached_fetch(url, capture_dir=capture_dir, offline=offline, refresh=refresh)
                    games = parse_presto_calendar(body, conference_slug=conference.slug, source_url=url,
                        sport=selected_sport, start=start, end=end, errors=errors)
                else:
                    page = cached_fetch(url, capture_dir=capture_dir, offline=offline, refresh=refresh)
                    api = calendar_api_url(page, calendar_url=url, start=start, end=end)
                    body = cached_fetch(api, capture_dir=capture_dir, offline=offline, refresh=refresh)
                    games = parse_calendar_json(body, conference_slug=conference.slug, source_url=url,
                                                 sport=selected_sport, start=start, end=end, errors=errors)
                for game in games:
                    for side in ('away', 'home'):
                        if side in game.get('unresolved_sides', []):
                            continue
                        metadata = game.get(side + '_source') or {}
                        source['opponents'].append({'label': game[side + '_team_name'], 'athletics_url': metadata.get('athletics_url', ''),
                                                    'date_label': game['date'].isoformat(), 'box_score_url': game.get('box_score_url', ''),
                                                    'source_event_id': game['source_event_id']})
                source.update(status='partial' if errors else 'ok', parser_errors=errors, sha256=hashlib.sha256(body).hexdigest(), api_url=api)
                if not games:
                    source.update(status='error', error='No calendar games found; coverage is unresolved.')
            except (SourceError, OSError, ValueError, KeyError) as exc:
                source['error'] = str(exc)
            sources.append(source)
    teams = list(RealTeam.objects.exclude(conference__is_sample=True))
    annual_ids = set(ConferenceMembership.objects.filter(season=season, conference__is_sample=False).values_list('team_id', flat=True))
    candidates = _candidates(sources, teams, annual_ids)
    return {'schema': 1, 'season': season, 'sport': sport, 'conferences': sorted({row.conference.slug for row in selected}),
            'requested_programs': requested_count, 'selected_programs': len(selected), 'limited': len(selected) < requested_count,
            'offline': offline, 'workers': workers, 'sources': sources, 'candidates': candidates,
            'summary': {'sources': dict(Counter(source['status'] for source in sources)),
                        'candidates': dict(Counter(item['status'] for item in candidates))},
            'notice': 'Opponent appearances identify candidates only. Verify NCAA division and annual conference membership before import.'}
