"""Fetch, capture, and parse official Sidearm sources without browser state.

All parsers are pure functions. Import commands validate complete sources before
writing. Captures include a SHA-256 digest for deterministic offline replay.
"""
import datetime as dt
import copy
import hashlib
import gzip
import ipaddress
import json
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from bs4 import BeautifulSoup


class SourceError(ValueError):
    pass


def canonical_url(url):
    try:
        parsed = urllib.parse.urlsplit(url)
        parsed.port
    except (TypeError, ValueError) as exc:
        raise SourceError('Source URL has an invalid host or port.') from exc
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
        raise SourceError('Source URL must be a public HTTP or HTTPS URL.')
    query = [(key, value) for key, value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
             if not key.lower().startswith('utm_') and key.lower() not in ('fbclid', 'gclid')]
    path = urllib.parse.quote(parsed.path or '/', safe="/%:@!$&'()*+,;=-._~")
    return urllib.parse.urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), path,
                                   urllib.parse.urlencode(sorted(query)), ''))


def _public_url(url):
    parsed = urllib.parse.urlsplit(canonical_url(url))
    try:
        addresses = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == 'https' else 80), type=socket.SOCK_STREAM)
    except OSError as exc:
        raise SourceError(f'Cannot resolve source host {parsed.hostname}.') from exc
    if not addresses or any(not ipaddress.ip_address(row[4][0]).is_global for row in addresses):
        raise SourceError('Source host must resolve to public addresses.')


def school_source_hosts(url):
    from league.catalog_sources import SCHOOL_REDIRECT_HOSTS
    host = (urllib.parse.urlsplit(url).hostname or '').lower().removeprefix('www.')
    allowed = {host} if host else set()
    for group in SCHOOL_REDIRECT_HOSTS:
        if host in group:
            allowed.update(group)
    return allowed


def require_source_host(url, expected_hosts):
    if expected_hosts is None:
        return
    values = [expected_hosts] if isinstance(expected_hosts, str) else expected_hosts
    allowed = {(urllib.parse.urlsplit(value if '://' in value else '//' + value).hostname or '').lower().removeprefix('www.') for value in values}
    host = (urllib.parse.urlsplit(url).hostname or '').lower().removeprefix('www.')
    if not host or host not in allowed:
        raise SourceError(f'School source host {host!r} is outside verified institution hosts {sorted(allowed)}.')


class _PublicRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, expected_hosts=None):
        super().__init__()
        self.expected_hosts = expected_hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        require_source_host(newurl, self.expected_hosts)
        _public_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_source(url, *, capture_dir=None, maximum_bytes=15_000_000, refresh=False, expected_hosts=None):
    from league.source_session import current_source_session, observe_source_request
    session = current_source_session()
    options = {'capture_dir': capture_dir, 'maximum_bytes': maximum_bytes,
               'refresh': refresh, 'expected_hosts': expected_hosts}
    if session is None:
        return _fetch_source(url, **options)
    options.update(refresh=True, capture_dir=capture_dir or session.capture_dir)
    with observe_source_request(url) as trace:
        return _fetch_source(url, **options, trace=trace)


def _fetch_source(url, *, capture_dir=None, maximum_bytes=15_000_000, refresh=False, expected_hosts=None, trace=None):
    url = canonical_url(url)
    require_source_host(url, expected_hosts)
    cache_index = Path(capture_dir) / ('url-' + hashlib.sha256(url.encode()).hexdigest() + '.index.json') if capture_dir else None
    if cache_index and cache_index.exists() and not refresh:
        pointer = json.loads(cache_index.read_text(encoding='utf-8'))
        filename = pointer['metadata']
        if Path(filename).name != filename:
            raise SourceError('Invalid source cache metadata path.')
        content, metadata = read_capture(cache_index.parent / filename)
        if pointer.get('requested_url', url) != url:
            raise SourceError('Source cache index does not identify the requested URL.')
        final_url = canonical_url(metadata['url'])
        require_source_host(final_url, expected_hosts)
        if pointer.get('final_url'):
            if final_url != pointer['final_url']:
                raise SourceError('Source cache metadata URL differs from the captured redirect destination.')
        elif final_url != url:
            # Earlier captures have no redirect provenance; only an HTTP to
            # HTTPS upgrade on the same public URL can be verified locally.
            upgraded = urllib.parse.urlsplit(url)._replace(scheme='https').geturl()
            if final_url != upgraded:
                raise SourceError('Source cache identity differs from the requested URL. Refresh this source.')
        return content
    if os.environ.get('FANTASY_SOURCE_OFFLINE', '').lower() in ('1', 'true', 'yes'):
        raise SourceError(f'No captured response for {url}; offline source mode blocks network requests.')
    _public_url(url)
    request = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (compatible; FantasyD3Baseball/1.0)',
                                                  'Accept': 'text/html,application/json,application/pdf'})
    try:
        time.sleep(0.25)
        if trace is not None:
            trace['http_attempted'] = True
        with urllib.request.build_opener(_PublicRedirect(expected_hosts)).open(request, timeout=45) as response:
            final_url = response.geturl()
            if trace is not None:
                trace.update(final_url=final_url, http_status=response.status)
            require_source_host(final_url, expected_hosts)
            content = response.read(maximum_bytes + 1)
            content_type = response.headers.get('Content-Type', '')
    except (OSError, urllib.error.URLError) as exc:
        if trace is not None and isinstance(exc, urllib.error.HTTPError):
            trace['http_status'] = exc.code
        raise SourceError(f'Cannot fetch {url}: {exc}') from exc
    if len(content) > maximum_bytes:
        raise SourceError(f'Source exceeds {maximum_bytes} bytes: {url}')
    if trace is not None:
        trace.update(sha256=hashlib.sha256(content).hexdigest(), bytes=len(content), content_type=content_type)
    if capture_dir:
        metadata = capture_source(content, url=final_url, directory=capture_dir, content_type=content_type)
        cache_index.write_text(json.dumps({'metadata': metadata['metadata_file'],
                                          'requested_url': url, 'final_url': canonical_url(final_url)}) + '\n', encoding='utf-8')
    return content


def capture_source(content, *, url, directory, content_type='text/html', compress=False):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(content).hexdigest()
    extension = '.json' if 'json' in content_type else '.pdf' if content.startswith(b'%PDF') else '.html'
    if compress:
        extension += '.gz'
    filename = digest + extension
    target = directory / filename
    target.write_bytes(gzip.compress(content, mtime=0) if compress else content)
    metadata = {'schema': 1, 'url': url, 'fetched_at': dt.datetime.now(dt.timezone.utc).isoformat(),
                'sha256': digest, 'file': filename, 'content_type': content_type}
    metadata['metadata_file'] = digest + '-' + hashlib.sha256(canonical_url(url).encode()).hexdigest()[:16] + '.source.json'
    metadata_text = json.dumps(metadata, indent=2) + '\n'
    (directory / metadata['metadata_file']).write_text(metadata_text, encoding='utf-8')
    # Keep existing fixture metadata paths readable. A content digest can have
    # multiple source URLs, so this alias must never overwrite another origin.
    legacy = directory / (digest + '.source.json')
    if not legacy.exists() or json.loads(legacy.read_text(encoding='utf-8'))['url'] == url:
        legacy.write_text(metadata_text, encoding='utf-8')
    return metadata


def read_capture(metadata_path):
    path = Path(metadata_path)
    metadata = json.loads(path.read_text(encoding='utf-8'))
    filename = metadata['file']
    if Path(filename).name != filename:
        raise SourceError('Capture file must be in the metadata directory.')
    content = (path.parent / filename).read_bytes()
    if filename.endswith('.gz'):
        try:
            content = gzip.decompress(content)
        except (OSError, EOFError) as exc:
            raise SourceError('Capture compression is invalid.') from exc
    if hashlib.sha256(content).hexdigest() != metadata['sha256']:
        raise SourceError('Capture checksum does not match.')
    return content, metadata


def normalize_name(value):
    import unicodedata
    text = unicodedata.normalize('NFKD', str(value)).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]', '', text)


def parse_position(value):
    text = str(value).upper()
    for phrase, abbreviation in {'FIRST BASE': '1B', 'SECOND BASE': '2B', 'THIRD BASE': '3B',
                                 'SHORTSTOP': 'SS', 'RIGHT HANDED PITCHER': 'RHP',
                                 'LEFT HANDED PITCHER': 'LHP', 'DESIGNATED HITTER': 'DH'}.items():
        text = text.replace(phrase, abbreviation)
    tokens = re.split(r'[/,\s-]+', text.replace('.', '').strip())
    if any(token in {'P', 'RHP', 'LHP', 'SP', 'RP', 'PITCHER', 'PITCHERS'} for token in tokens):
        return 'P'
    if 'C' in tokens or 'CATCHER' in tokens:
        return 'C'
    if any(token in {'IF', 'IN', 'INF', 'INFIELD', 'INFIELDER', '1B', '2B', '3B', 'SS', 'DH', 'DP', 'U', 'UT', 'UTIL', 'UTL', 'UTILITY', 'MIF', 'MI', 'CI', 'CIF'} for token in tokens):
        return 'IF'
    if any(token in {'OF', 'CF', 'RF', 'LF', 'OUTFIELD', 'OUTFIELDER'} for token in tokens):
        return 'OF'
    raise SourceError(f'Unknown baseball position {value!r}.')


def _class_year(value):
    text = str(value).lower().strip().replace('.', '')
    text = re.sub(r'^(?:r-|redshirt\s+)', '', text)
    return {'fr': 'FY', 'freshman': 'FY', 'first year': 'FY', 'first-year': 'FY', 'fy': 'FY',
            'so': 'SO', 'sophomore': 'SO', 'soph': 'SO', 'jr': 'JR', 'junior': 'JR',
            'sr': 'SR', 'senior': 'SR', 'gr': 'GR', 'grad': 'GR', 'graduate student': 'GR',
            'graduate': 'GR', 'fifth year': 'GR', '5th': 'GR'}.get(text, '')


def _split_full_name(value):
    name = re.sub(r'\s+', ' ', str(value)).strip()
    if ',' in name:
        parts = [part.strip() for part in name.split(',') if part.strip()]
        suffixes = {'jr': 'Jr.', 'sr': 'Sr.', 'ii': 'II', 'iii': 'III', 'iv': 'IV', 'v': 'V'}
        def suffix(part):
            return suffixes.get(part.lower().rstrip('.'))
        if len(parts) == 2 and suffix(parts[1]) and ' ' in parts[0]:
            first_last = parts[0].split(' ', 1)
            return first_last[0], first_last[1] + ' ' + suffix(parts[1])
        if len(parts) == 3 and suffix(parts[1]):
            return parts[2], parts[0] + ' ' + suffix(parts[1])
        if len(parts) == 3 and suffix(parts[2]):
            return parts[1], parts[0] + ' ' + suffix(parts[2])
        if len(parts) == 2:
            return parts[1], parts[0]
        raise SourceError(f'Cannot split comma-separated player name {value!r}.')
    names = name.split(' ', 1)
    if len(names) != 2 or not all(names):
        raise SourceError(f'Cannot split player name {value!r}.')
    return names[0], names[1]


def _roster_position(value, *, allow_unknown_positions):
    if re.search(r'\b(?:asst|assistant|coach|staff|mgr|manager)\b', str(value), re.I):
        raise SourceError(f'Roster role {value!r} requires verified staff classification.')
    try:
        return parse_position(value)
    except SourceError:
        if not allow_unknown_positions:
            raise
        return 'UNK'


def _roster_name(anchor, *, cell=None):
    """Use explicit name boundaries and remove only identified UI decorations."""
    cleaned = BeautifulSoup(str(anchor), 'html.parser')
    for decoration in cleaned.select('.sidearm-roster-player-jersey,.sidearm-roster-player-jersey-number,.jersey-number,.sidearm-roster-player-position,.sidearm-roster-player-position-long-short,.sr-only,.visually-hidden,button'):
        decoration.decompose()
    displayed = cleaned.get_text(' ', strip=True)
    aria = re.fullmatch(r'(.+?)\s+-\s+View Full Bio', anchor.get('aria-label', ''), re.I)
    corroborating = {normalize_name(displayed)}
    if aria:
        corroborating.add(normalize_name(aria[1]))
    # Sidearm's table data-sort explicitly distinguishes compound given names
    # from compound family names. A matching full-name source must corroborate it.
    ordered = cell.get('data-sort', '') if cell is not None else ''
    if ordered and ',' in ordered:
        first, last = _split_full_name(ordered)
        if normalize_name(first + ' ' + last) not in corroborating:
            raise SourceError('Structured roster name disagrees with its linked athlete label.')
    else:
        first_node = cleaned.select_one('.sidearm-roster-player-first-name')
        last_node = cleaned.select_one('.sidearm-roster-player-last-name')
        if first_node is not None and last_node is not None:
            first, last = first_node.get_text(' ', strip=True), last_node.get_text(' ', strip=True)
        else:
            first, last = _split_full_name(displayed)
    if not first or not last or re.search(r'\d', first + last):
        raise SourceError('Roster athlete name contains unexplained numeric decoration or an empty name.')
    return first, last


def _roster_cell_text(cell):
    value = copy.copy(cell)
    for label in value.select('.label'):
        label.decompose()
    return value.get_text(' ', strip=True)


def _roster_photo(cell, *, source_url):
    """Read a portrait explicitly attached to an athlete's validated name cell."""
    image = cell.select_one('.player-image img, .headshot img')
    value = (image.get('data-src') or image.get('data-original') or image.get('src')) if image else ''
    if not value:
        for node in cell.select('.player-image[style], .player-image [style]'):
            match = re.search(r'''(?:^|;)\s*background-image\s*:\s*url\(\s*(['"]?)(.*?)\1\s*\)''', node.get('style', ''), re.I)
            if match:
                value = match[2]
                break
    if not value or value.startswith('data:'):
        return ''
    return canonical_url(urllib.parse.urljoin(source_url, value))


def roster_season_matches(soup, *, season, sport):
    """Read one actual roster heading; spring sports use a range's ending year."""
    if sport not in {'baseball', 'softball'}:
        return False
    strong, secondary = [], []
    for tag in soup.select('title,h1,h2,table caption'):
        text = ' '.join(tag.get_text(' ', strip=True).split())
        label = re.split(r'\s+[|\-\u2013\u2014]\s+', text, maxsplit=1)[0]
        if not (re.search(rf'\b{sport}\s+roster(?:\s*\(PDF\))?$', label, re.I)
                or re.search(rf'\broster\s*\(?{sport}\)?$', label, re.I)):
            continue
        other = 'softball' if sport == 'baseball' else 'baseball'
        if re.search(rf'\b{other}\b', label, re.I):
            continue
        matches = list(re.finditer(r'\b((?:19|20|21)\d{2})(?:\s*[-\u2013\u2014/]\s*(\d{4}|\d{2}))?\b', label))
        if len(matches) != 1:
            continue
        start, end = matches[0].groups()
        year = int(start)
        if end:
            ending = int(end) if len(end) == 4 else year // 100 * 100 + int(end)
            if len(end) == 2 and ending <= year:
                ending += 100
            if ending != year + 1:
                return False
            year = ending
        (strong if tag.name in {'title', 'h1'} else secondary).append(year)
    return set(strong or secondary) == {season}


def parse_roster(html, *, source_url, season, sport='baseball', position_overrides=None, allow_unknown_positions=False):
    soup = BeautifulSoup(html, 'html.parser')
    if sport not in ('baseball', 'softball'):
        raise SourceError('Sport must be baseball or softball.')
    if not roster_season_matches(soup, season=season, sport=sport):
        raise SourceError(f'The page does not identify a {season} {sport} roster.')
    players = []
    for table in soup.find_all('table'):
        headers = [re.sub(r'[^a-z]', '', cell.get_text(' ', strip=True).lower()) for cell in table.select('thead tr:last-child th')]
        name_index = next((i for i, key in enumerate(headers) if key in ('fullname', 'name', 'player')), None)
        position_index = next((i for i, key in enumerate(headers) if key in ('pos', 'position', 'positions')), None)
        year_index = next((i for i, key in enumerate(headers) if key in ('yr', 'year', 'cl', 'class', 'academicclass', 'academicyear')), None)
        if name_index is None or position_index is None:
            continue
        for row in table.select('tbody tr'):
            cells = row.find_all(['td', 'th'], recursive=False)
            if len(cells) <= max(name_index, position_index):
                if not row.get_text(' ', strip=True):
                    continue
                raise SourceError('Roster row is missing a player name or position cell.')
            name_cell = cells[name_index]
            anchor = next((link for link in name_cell.find_all('a', href=True)
                           if link.get_text(' ', strip=True)), None)
            first, last = _roster_name(anchor if anchor else name_cell, cell=name_cell)
            href = urllib.parse.urljoin(source_url, anchor['href']) if anchor else ''
            source_id = urllib.parse.urlsplit(href).path.rstrip('/').split('/')[-1] if href else ''
            raw_position = _roster_cell_text(cells[position_index])
            if raw_position.lower() in {'manager', 'mgr', 'student manager', 'team manager'}:
                continue
            raw_position = (position_overrides or {}).get(source_id, raw_position)
            players.append({'first_name': first, 'last_name': last,
                            'position': _roster_position(raw_position, allow_unknown_positions=allow_unknown_positions),
                            'class_year': _class_year(_roster_cell_text(cells[year_index])) if year_index is not None else '',
                            'season': season, 'source_id': source_id, 'source_url': href,
                            'photo_url': _roster_photo(name_cell, source_url=source_url)})
    if not players:
        # Sidearm list layouts expose names and position as separate fields.
        for row in soup.select('li.sidearm-roster-player'):
            name = row.select_one('.sidearm-roster-player-name a')
            position = row.select_one('.sidearm-roster-player-position, .sidearm-roster-player-position-long-short')
            if name is None or position is None:
                raise SourceError('Roster cards are missing a name or position.')
            first, last = _roster_name(name)
            href = urllib.parse.urljoin(source_url, name.get('href', ''))
            year = row.select_one('.sidearm-roster-player-academic-year')
            players.append({'first_name': first, 'last_name': last, 'position': _roster_position(position.get_text(' ', strip=True), allow_unknown_positions=allow_unknown_positions),
                            'class_year': _class_year(year.get_text(' ', strip=True)) if year else '', 'season': season,
                            'source_id': urllib.parse.urlsplit(href).path.rstrip('/').split('/')[-1], 'source_url': href})
    if not players:
        raise SourceError('No supported baseball roster rows found. Supply a Sidearm roster table or card layout.')
    seen = set()
    for player in players:
        key = player['source_id'] or (normalize_name(player['first_name']), normalize_name(player['last_name']))
        if key in seen:
            raise SourceError(f'Duplicate player identity in roster: {player["first_name"]} {player["last_name"]}.')
        seen.add(key)
    photos = {}
    for card in soup.select('li.sidearm-roster-player'):
        anchor = card.select_one('.sidearm-roster-player-name a[href]')
        image = card.select_one('.sidearm-roster-player-image img')
        if anchor and image:
            image_url = image.get('data-src') or image.get('data-original') or image.get('src')
            if image_url and not image_url.startswith('data:'):
                photos[urllib.parse.urlsplit(anchor['href']).path.rstrip('/').split('/')[-1]] = canonical_url(urllib.parse.urljoin(source_url, image_url))
    for player in players:
        player['photo_url'] = photos.get(player['source_id'], player.get('photo_url', ''))
    return players


def parse_program_logo(content, *, source_url):
    """Read an explicit primary school brand image from its official page."""
    soup = BeautifulSoup(content, 'html.parser')
    for image in soup.find_all('img'):
        value = image.get('data-src') or image.get('src') or ''
        if re.search(r'/logo[_-]main\.(?:svg|png|webp|jpe?g)(?:\?|$)', value, re.I):
            return canonical_url(urllib.parse.urljoin(source_url, value))
    return ''


def calendar_api_url(html, *, calendar_url, start, end):
    text = html.decode('utf-8', errors='replace') if isinstance(html, bytes) else html
    sport = re.search(r'var\s+sport_id\s*=\s*(\d+)', text)
    if not sport or '/services/responsive-calendar.ashx' not in text:
        raise SourceError('Unsupported calendar format: Sidearm responsive calendar API was not found.')
    params = urllib.parse.urlencode({'start': start.isoformat(), 'end': end.isoformat() + ' 23:59:59',
                                    'sport_id': sport.group(1), 'school_id': 0})
    return urllib.parse.urljoin(calendar_url, '/services/responsive-calendar.ashx') + '?' + params


def _number(value, label):
    if isinstance(value, bool) or not re.fullmatch(r'\d+', str(value).strip()):
        raise SourceError(f'{label} must be a nonnegative integer, got {value!r}.')
    return int(str(value).strip())


def parse_calendar_json(content, *, conference_slug, source_url, start, end, sport='baseball', errors=None):
    try:
        payload = json.loads(content)
    except (TypeError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise SourceError('Calendar source is not JSON.') from exc
    if not isinstance(payload, list):
        raise SourceError('Calendar source must contain a list of games.')
    deduped = {}
    quarantined = set()
    for index, event in enumerate(payload):
        try:
            item = _calendar_event(event, conference_slug=conference_slug, source_url=source_url,
                                    start=start, end=end, sport=sport)
            if item is None:
                continue
            key = item['source_event_id']
            if key in quarantined:
                continue
            if key in deduped:
                old = deduped[key]
                identity_fields = ('date', 'away_team_name', 'home_team_name', 'away_score', 'home_score', 'status')
                old_time, new_time = _time_key(old['game_time']), _time_key(item['game_time'])
                utc_conflict = old.get('start_time_utc') and item.get('start_time_utc') and old['start_time_utc'] != item['start_time_utc']
                local_time_conflict = (old.get('source_timezone') == item.get('source_timezone') and old_time != dt.time.max
                                       and new_time != dt.time.max and old_time != new_time)
                if any(old[field] != item[field] for field in identity_fields) or utc_conflict or local_time_conflict:
                    del deduped[key]
                    quarantined.add(key)
                    raise SourceError(f'Conflicting paired calendar events: {key}.')
                if not old['box_score_url']:
                    old['box_score_url'] = item['box_score_url']
                for side in ('away', 'home'):
                    old_metadata, new_metadata = old[side + '_source'], item[side + '_source']
                    old_metadata['aliases'] = list(dict.fromkeys([*old_metadata['aliases'], *new_metadata['aliases']]))
                    for field in ('athletics_url', 'logo_url'):
                        if not old_metadata.get(field):
                            old_metadata[field] = new_metadata.get(field, '')
            else:
                deduped[key] = item
        except (SourceError, KeyError, TypeError, ValueError) as exc:
            failure = exc if isinstance(exc, SourceError) else SourceError(f'Invalid calendar game record: {exc}')
            if errors is None:
                raise failure from exc
            errors.append({'source_id': event.get('id') if isinstance(event, dict) else None,
                           'date': event.get('date') if isinstance(event, dict) else None,
                           'record_index': index, 'source_url': source_url, 'error': str(failure)})
    from league.calendar_reviews import apply_reviewed_calendar_aliases
    apply_reviewed_calendar_aliases(deduped)
    # Separate event IDs occasionally repeat one completed fixture. Exact
    # scores, participants, time and URL establish that duplicate; retain its
    # source IDs without inventing a second doubleheader game.
    identical = {}
    for key, game in list(deduped.items()):
        if game['status'] != 'FINAL' or not game['box_score_url'] or _time_key(game['game_time']) == dt.time.max:
            continue
        team_scores = tuple(sorted([(normalize_name(game['home_team_name']), game['home_score']),
                                    (normalize_name(game['away_team_name']), game['away_score'])]))
        fingerprint = (game['date'], team_scores, _time_key(game['game_time']), game['box_score_url'])
        if fingerprint in identical:
            kept = identical[fingerprint]
            def explicit_home(item):
                details = item.get('source_details', {})
                return details.get('location_indicator') != 'N' or details.get('neutral_hometeam') is not None
            if kept['home_team_name'] != game['home_team_name'] and explicit_home(kept) and explicit_home(game):
                failure = SourceError('Duplicate source URL has conflicting explicit home/away assignments.')
                if errors is None:
                    raise failure
                for conflict in [kept, game]:
                    errors.append({'source_id': conflict['source_details']['event_id'], 'date': conflict['date'].isoformat(),
                                   'source_url': source_url, 'error': str(failure)})
                deduped.pop(kept['source_event_id'], None)
                deduped.pop(key, None)
                continue
            if not explicit_home(kept) and explicit_home(game):
                original_key = kept['source_event_id']
                kept.update(game)
                kept['source_event_id'] = original_key
            kept['duplicate_source_event_ids'] = list(dict.fromkeys([*kept.get('duplicate_source_event_ids', []), key]))
            del deduped[key]
        else:
            identical[fingerprint] = game
    groups = {}
    for game in sorted(deduped.values(), key=lambda item: (item['date'], _time_key(item['game_time']), item['source_event_id'])):
        group = (game['date'], *sorted([normalize_name(game['home_team_name']), normalize_name(game['away_team_name'])]))
        groups[group] = groups.get(group, 0) + 1
        game['game_number'] = groups[group]
        if game['status'] == 'FINAL' and game.get('start_time_utc') and _time_key(game['game_time']) != dt.time.max:
            host_scores = []
            for side in ('away', 'home'):
                host = (urllib.parse.urlsplit(game[side + '_source']['athletics_url']).hostname or '').lower().removeprefix('www.')
                if host and game[side + '_score'] is not None:
                    host_scores.append((host, game[side + '_score']))
            if len(host_scores) == 2 and host_scores[0][0] != host_scores[1][0]:
                facts = [sport, game['start_time_utc'].isoformat(), game['game_number'], sorted(host_scores)]
                game['source_details']['display_fixture_key'] = 'v1:' + hashlib.sha256(json.dumps(facts, separators=(',', ':')).encode()).hexdigest()
    display_groups = {}
    for game in deduped.values():
        display_key = game.get('source_details', {}).get('display_fixture_key')
        if display_key:
            display_groups.setdefault(display_key, []).append(game)
    for games in display_groups.values():
        if len(games) > 1:
            for game in games:
                game['source_details'].pop('display_fixture_key', None)
    return list(deduped.values())


def _calendar_event(event, *, conference_slug, source_url, start, end, sport):
    if not isinstance(event, dict) or (event.get('sport') or {}).get('global_sport_shortname') not in (None, sport):
        raise SourceError('Calendar contains an unsupported game record.')
    try:
        date = dt.date.fromisoformat(event['date'][:10])
        school, opponent = event['school'], event['opponent']
        indicator = event['location_indicator']
        event_id = _number(event['id'], 'event id')
        if indicator not in ('H', 'A', 'N'):
            raise SourceError(f'Unknown location indicator {indicator!r}.')
        neutral_home = event.get('neutral_hometeam')
        if neutral_home is not None and not isinstance(neutral_home, bool):
            raise SourceError('Neutral home-team designation must be true, false, or null.')
        school_is_away = indicator == 'A' or (indicator == 'N' and neutral_home is False)
        away, home = (school, opponent) if school_is_away else (opponent, school)
        away_name, home_name = away['title'], home['title']
    except (KeyError, TypeError, ValueError) as exc:
        raise SourceError(f'Invalid calendar game record: {exc}') from exc
    if not start <= date <= end:
        return None
    result = event.get('result') or {}
    school_score = result.get('team_score')
    opponent_score = result.get('opponent_score')
    home_score = away_score = None
    if (school_score in (None, '')) != (opponent_score in (None, '')):
        raise SourceError(f'Calendar event {event_id} has only one score.')
    if school_score not in (None, '') and opponent_score not in (None, ''):
        school_score = _number(school_score, 'school score')
        opponent_score = _number(opponent_score, 'opponent score')
        away_score, home_score = (school_score, opponent_score) if school_is_away else (opponent_score, school_score)
    result_status = result.get('status')
    notes = ' '.join(str(value) for value in [event.get('result_text'), result.get('prescore_info'), result.get('postscore_info')] if value)
    if event.get('status') == 'C' or re.search(r'\bcancell?ed\b', notes, re.I):
        status = 'CANCELLED'
    elif event.get('status') == 'P' or re.search(r'\b(?:postponed|ppd|moved to|rescheduled to)\b', notes, re.I):
        status = 'POSTPONED'
    elif re.search(r'\b(?:suspended|halted)\b', notes, re.I):
        status = 'SUSPENDED'
    elif result_status == 'I' or re.search(r'\bin progress\b', notes, re.I):
        status = 'IN_PROGRESS'
    elif result_status in {'W', 'L', 'T'}:
        if home_score is None or away_score is None:
            raise SourceError(f'Final calendar event {event_id} is missing its final scores.')
        status = 'FINAL'
    elif home_score is not None and (home_score or away_score or (result.get('boxscore') or {}).get('url')):
        status = 'FINAL'
    else:
        # Publishers sometimes initialize an upcoming scoreboard to 0-0.
        # Scores alone cannot establish that this game has finished.
        status = 'UPCOMING'
    unresolved = []
    names = {'away': away_name, 'home': home_name}
    for side, name in names.items():
        if name is not None and not isinstance(name, str):
            raise SourceError(f'Calendar {side} participant name is not text.')
        if not name or not normalize_name(name) or normalize_name(name) in {'tba', 'tbd', 'unknown', 'none', 'tobedetermined', 'tobeannounced'}:
            if status == 'FINAL':
                raise SourceError(f'Finished calendar event {event_id} is missing its {side} participant identity.')
            names[side] = 'TBA'
            unresolved.append(side)
        else:
            names[side] = ' '.join(name.split())
    away_name, home_name = names['away'], names['home']
    if not unresolved and normalize_name(away_name) == normalize_name(home_name):
        raise SourceError('Calendar game has identical opponents.')
    box = result.get('boxscore') or {}
    box_url = canonical_url(urllib.parse.urljoin(source_url, box['url'])) if box.get('url') else ''
    other_id = event.get('opp_game_id')
    # Conference calendars list each in-conference game from both schools.
    # Their paired event IDs identify one fixture without collapsing a DH.
    identity = min(event_id, _number(other_id, 'opponent event id')) if other_id else event_id
    key = f'{conference_slug}:{sport}:{identity}'
    start_time_utc = None
    if event.get('date_utc') and not event.get('tba') and not event.get('all_day'):
        try:
            start_time_utc = dt.datetime.fromisoformat(event['date_utc'].replace('Z', '+00:00'))
            if start_time_utc.tzinfo is None:
                start_time_utc = start_time_utc.replace(tzinfo=dt.timezone.utc)
            start_time_utc = start_time_utc.astimezone(dt.timezone.utc)
        except (TypeError, AttributeError, ValueError) as exc:
            raise SourceError(f'Invalid UTC start time for calendar event {event_id}.') from exc
    item = {'source_event_id': key, 'date': date, 'away_team_name': away_name,
            'home_team_name': home_name, 'game_time': event.get('time') or '',
            'away_score': away_score, 'home_score': home_score, 'status': status,
            'box_score_url': box_url, 'game_number': 1, 'sport': sport,
            'source_url': canonical_url(source_url), 'source_timezone': event.get('timezone') or '',
            'start_time_utc': start_time_utc,
            'source_details': {'event_id': str(event_id), 'event_status': event.get('status'),
                               'result_status': result_status, 'result_text': event.get('result_text') or '',
                               'local_datetime': event.get('date'), 'utc_datetime': event.get('date_utc'),
                               'location_indicator': indicator, 'neutral_hometeam': event.get('neutral_hometeam'),
                               'tba': bool(event.get('tba')), 'all_day': bool(event.get('all_day'))}}
    if unresolved:
        item['unresolved_sides'] = unresolved
    for side, source_team in [('away', away), ('home', home)]:
        from league.catalog_sources import SOURCE_HOST_ALIASES, SOURCE_NAME_ALIASES
        athletics_host = (urllib.parse.urlsplit(source_team.get('athletics_website') or '').hostname or '').lower().removeprefix('www.')
        item[side + '_source'] = {
            'aliases': list(dict.fromkeys([*(str(source_team[key]) for key in ('short_display', 'schedule_display', 'abbreviation', 'statcrew_team_id') if source_team.get(key)),
                                           *SOURCE_HOST_ALIASES.get(athletics_host, []),
                                           *SOURCE_NAME_ALIASES.get(normalize_name(source_team.get('title') or ''), [])])),
            'logo_url': urllib.parse.urljoin(source_url, (source_team.get('image') or {}).get('url', '')) if (source_team.get('image') or {}).get('url') else '',
            'athletics_url': source_team.get('athletics_website') or '',
        }
    return item


def _time_key(value):
    value = str(value).upper().replace('.', '').replace(' ', '')
    try:
        return dt.datetime.strptime(value, '%I:%M%p').time()
    except ValueError:
        return dt.time.max


HITTING_COLUMNS = {'ab': 'AB', 'runs': 'R', 'hits': 'H', 'doubles': '2B', 'triples': '3B',
                   'hr': 'HR', 'rbi': 'RBI', 'bb': 'BB', 'so': 'SO', 'sb': 'SB', 'cs': 'CS', 'hbp': 'HBP'}
PITCHING_COLUMNS = {'outs': 'IP', 'hits': 'H', 'runs': 'R', 'er': 'ER', 'bb': 'BB', 'so': 'SO', 'hr': 'HR'}


def parse_outs(value):
    match = re.fullmatch(r'(\d+)(?:\.([012]))?', str(value).strip())
    if not match:
        raise SourceError(f'Invalid baseball innings {value!r}. Use whole innings plus 0, 1, or 2 outs.')
    return int(match.group(1)) * 3 + int(match.group(2) or 0)


def _player_name(cell):
    cell = BeautifulSoup(str(cell), 'html.parser')
    for decoration in cell.select('.mobile-jersey-number, .hide, .sr-only, .visually-hidden'):
        decoration.decompose()
    text = cell.get_text(' ', strip=True)
    text = re.sub(r'^[^\w]+', '', text).strip()
    text = re.sub(r'\s*\([^)]*\)\s*$', '', text)
    text = re.sub(r'^(?:p|c|1b|2b|3b|ss|lf|cf|rf|of|dh|ph|pr)(?:/[a-z0-9]+)*\s+', '', text, flags=re.I)
    text = re.sub(r'\s+(?:p|c|1b|2b|3b|ss|lf|cf|rf|of|dh|ph|pr)(?:/[a-z0-9]+)*$', '', text, flags=re.I)
    # Abbreviated visiting-team names: J.COLLINS, M.O'NEILL, LSCHWARTZMAN.
    match = re.fullmatch(r"([A-Za-z])\.([A-Za-z][A-Za-z'\u2019\-]+)", text)
    if match:
        return match.group(1), match.group(2)
    if re.fullmatch(r"[A-Z][A-Z'\-]{3,}", text):
        return text[0], text[1:]
    if re.fullmatch(r"[A-Za-z][A-Za-z'\u2019\-]+", text):
        # Preserve surname-only opponent rows for totals validation. Matching
        # against a real roster still fails without a given name or initial.
        return '', text
    return _split_full_name(text)


def _strip_suffix(value):
    return re.sub(r'\s+(?:jr\.?|sr\.?|ii|iii|iv|v)$', '', value, flags=re.I).strip()


def match_name(first, last, candidates):
    """Return one exact/initial match. Never match across teams or seasons."""
    full_key = normalize_name(_strip_suffix(f'{first} {last}'))
    full_matches = [row for row in candidates if normalize_name(_strip_suffix(f'{row["first_name"]} {row["last_name"]}')) == full_key]
    if len(full_matches) == 1:
        return full_matches[0]
    if len(full_matches) > 1:
        raise SourceError(f'Ambiguous complete player name: {first} {last}.')
    first_key = normalize_name(first)
    last_key = normalize_name(_strip_suffix(last))
    found = [row for row in candidates if normalize_name(_strip_suffix(row['last_name'])) == last_key
             and normalize_name(row['first_name']) == first_key]
    if len(found) == 1:
        return found[0]
    if len(found) > 1:
        raise SourceError(f'Ambiguous player: {first} {last}.')
    if len(first_key) == 1 or (first.endswith('.') and len(first_key) >= 2):
        found = [row for row in candidates if normalize_name(_strip_suffix(row['last_name'])) == last_key
                 and normalize_name(row['first_name']).startswith(first_key)]
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            raise SourceError(f'Ambiguous player initial: {first} {last}.')
    # Captured Statcrew fields truncate the entire name at 12 or 20
    # characters. Restrict prefix matching to those formats and a long
    # surname prefix; ambiguous siblings remain errors.
    if len(f'{first} {last}') in (12, 20) and (len(last_key) >= 4 or (len(first_key) >= 5 and len(last_key) >= 2)):
        found = [row for row in candidates if normalize_name(_strip_suffix(row['last_name'])).startswith(last_key)
                 and (normalize_name(row['first_name']).startswith(first_key) if len(first_key) == 1 or first.endswith('.')
                      else normalize_name(row['first_name']) == first_key)]
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            raise SourceError(f'Ambiguous truncated player: {first} {last}.')
    if len(first_key) == 1:
        surname_tokens = normalize_name(_strip_suffix(last))
        found = [row for row in candidates if len(_strip_suffix(row['last_name']).split()) > 1
                 and normalize_name(_strip_suffix(row['last_name']).split()[-1]) == surname_tokens
                 and normalize_name(row['first_name']).startswith(first_key)]
        if len(found) == 1:
            return found[0]
    return None


def _team_label(label, teams):
    decorated = re.sub(r'^\s*(?:no\.?|#)\s*\d+(?:/\d+)*\s+', '', label, flags=re.I)
    cleaned = re.sub(r'\b(?:baseball|softball|batting|hitting|pitching|stats|statistics)\b|\d+', ' ', decorated, flags=re.I)
    cleaned = re.sub(r'[-\u2013\u2014:]|\s+', ' ', cleaned).strip()
    key = normalize_name(cleaned)
    matches = []
    for name, aliases in teams.items():
        if key in {normalize_name(alias) for alias in [name, *aliases]}:
            matches.append(name)
    if not matches:
        for name in teams:
            words = re.findall(r'[a-z]+', name.lower())
            initialism = ''.join(word[0] for word in words if word not in {'of', 'and'})
            if len(initialism) >= 3 and key == initialism:
                matches.append(name)
            elif name.lower().startswith('the ') and key == initialism[1:]:
                matches.append(name)
    if not matches:
        # Publisher display conventions differ between conference feeds and
        # box scores. Only exact normalized token sets within the known two
        # opponents qualify; never choose by overlap or roster size.
        def display_tokens(value):
            value = re.sub(r'\([^)]*\)', '', value.lower())
            substitutions = {'wash': 'washington', 'jeff': 'jefferson', 'penn': 'pennsylvania',
                             'mt': 'mount', 'wis': 'wisconsin', 'wm': 'william', 'conn': 'connecticut',
                             'va': 'virginia', 'tex': 'texas', 'me': 'maine', 'neb': 'nebraska', 'cal': 'california'}
            tokens = re.findall(r'[a-z]+', value)
            ignored = {'the', 'of', 'at', 'and', 'college', 'col', 'coll', 'university', 'univ', 'uni', 'u', 'suny', 'st', 'saint', 'state'}
            return frozenset(substitutions.get(token, token) for token in tokens if token not in ignored)
        token_key = display_tokens(cleaned)
        if token_key:
            def qualifiers(value):
                variants = {'ct': 'connecticut', 'conn': 'connecticut', 'ma': 'massachusetts',
                            'mass': 'massachusetts', 'me': 'maine', 'ny': 'newyork',
                            'nc': 'northcarolina', 'ri': 'rhodeisland', 'tx': 'texas',
                            'pa': 'pennsylvania', 'mn': 'minnesota', 'minn': 'minnesota', 'il': 'illinois', 'ill': 'illinois',
                            'mo': 'missouri', 'va': 'virginia', 'tex': 'texas', 'wi': 'wisconsin', 'wis': 'wisconsin',
                            'ia': 'iowa', 'tn': 'tennessee', 'tenn': 'tennessee', 'in': 'indiana', 'ind': 'indiana',
                            'la': 'louisiana'}
                return {variants.get(normalize_name(part), normalize_name(part))
                        for part in re.findall(r'\(([^)]*)\)', value)}
            source_qualifiers = qualifiers(cleaned)
            for name, aliases in teams.items():
                variants = [alias for alias in [name, *aliases] if display_tokens(alias) == token_key]
                expected_qualifiers = set().union(*(qualifiers(alias) for alias in variants))
                if variants and not (source_qualifiers and expected_qualifiers and source_qualifiers != expected_qualifiers):
                    matches.append(name)
    if len(matches) != 1:
        raise SourceError(f'Cannot identify stat table team {label!r}; configure an exact school alias.')
    return matches[0]


def _notes_for_table(table, players):
    notes = table.find_next_sibling('dl')
    if notes is None:
        return
    stat_map = {'2B': 'doubles', '3B': 'triples', 'HR': 'hr', 'SB': 'sb', 'CS': 'cs', 'HBP': 'hbp'}
    for label in notes.select('dt'):
        field = stat_map.get(label.get_text(' ', strip=True).rstrip(':').upper())
        if field is None:
            continue
        values = label.find_next_sibling('dd')
        if values is None:
            raise SourceError('Batting note is missing its player list.')
        for fragment in re.split(r'\s*;\s*', values.get_text(' ', strip=True)):
            match = re.fullmatch(r'(.+?)(?:\s*\((\d+)\))?', fragment.strip())
            if not match:
                raise SourceError(f'Cannot parse batting note {fragment!r}.')
            first, last = _player_name(match.group(1))
            player = match_name(first, last, players)
            if player is None:
                raise SourceError(f'Batting note has an unknown player: {fragment!r}.')
            value = int(match.group(2) or 1)
            current = player[field]
            if current not in (0, value):
                raise SourceError(f'Conflicting {field} total for {first} {last}.')
            player[field] = value


def _attribute_pitching_home_runs(soup, output, teams, explicit_hr):
    """Attribute HR allowed when Sidearm omits that pitching column.

    Official inning play tables identify pitching changes and each home run.
    Duplicate responsive copies must agree exactly. Opposing batting notes
    independently constrain the total number attributed to each pitching staff.
    """
    if len(teams) != 2:
        return
    first, second = teams
    opponents = {first: second, second: first}
    needed = set()
    expected = {}
    for defense, offense in opponents.items():
        expected[defense] = sum(player['hr'] for player in output['hitting'][offense])
        if defense in explicit_hr:
            if sum(player['hr'] for player in output['pitching'][defense]) != expected[defense]:
                raise SourceError(f'{defense} pitching HR allowed differ from opposing batting home runs.')
        elif expected[defense]:
            needed.add(defense)
    if not needed:
        return
    current = {team: output['pitching'][team][0] for team in needed}
    seen = {}
    attributed = {team: 0 for team in needed}

    def pitcher_for_name(name, defense):
        try:
            given, surname = _player_name(name)
        except SourceError:
            # Some play feeds leave the given-name field empty after a
            # surname comma. Only the complete game's staff can resolve it.
            if not name.rstrip().endswith(',') or ',' in name.rstrip()[:-1] or not normalize_name(name):
                raise
            given, surname = '', name.rstrip().rstrip(',').strip()
        pitchers = output['pitching'][defense]
        match = match_name(given, surname, pitchers)
        if match is not None:
            return match
        # Some Statcrew play feeds print an initial followed by a comma and
        # surname ("K, Collins"). Resolve only within the complete game's
        # pitching staff, with the same ambiguity checks as other initials.
        comma_initial = re.fullmatch(r"([A-Za-z])\.?\s*,\s*([A-Za-z][A-Za-z'’ -]+)", name)
        if comma_initial:
            match = match_name(comma_initial[1], comma_initial[2], pitchers)
            if match is not None:
                return match
        reversed_initial = re.fullmatch(r"([A-Za-z][A-Za-z'’ -]+)\.\s+([A-Za-z])\.", name)
        if reversed_initial:
            match = match_name(reversed_initial[2], reversed_initial[1], pitchers)
            if match is not None:
                return match
        # The pitching table can contain a fixed-width abbreviated name while
        # the play text contains its full form. Check that direction as well.
        target = {'first_name': given, 'last_name': surname}
        matches = [pitcher for pitcher in pitchers if match_name(pitcher['first_name'], pitcher['last_name'], [target])]
        if not matches:
            raw_key = normalize_name(_strip_suffix(name))
            matches = [pitcher for pitcher in pitchers if normalize_name(_strip_suffix(pitcher['last_name'])) == raw_key]
        if not matches:
            source_parts = [normalize_name(part) for part in surname.split('-')]
            for pitcher in pitchers:
                given_key = normalize_name(given)
                target_first = normalize_name(pitcher['first_name'])
                first_matches = bool(given_key) and (target_first.startswith(given_key) or given_key.startswith(target_first))
                last_matches = normalize_name(_strip_suffix(pitcher['last_name'])) == normalize_name(_strip_suffix(surname))
                target_parts = [normalize_name(part) for part in _strip_suffix(pitcher['last_name']).split('-')]
                abbreviated_compound = (len(source_parts) > 1 and len(source_parts) == len(target_parts)
                                        and source_parts[-1] == target_parts[-1]
                                        and all(source == target or (len(source) == 1 and target.startswith(source))
                                                for source, target in zip(source_parts, target_parts)))
                source_last = normalize_name(_strip_suffix(surname))
                target_last = normalize_name(_strip_suffix(pitcher['last_name']))
                abbreviated_given_and_last = (len(given_key) == 1 and len(source_last) >= 5
                                              and target_first.startswith(given_key) and target_last.startswith(source_last))
                fixed_width_surname = (not given_key and len(name) == 12 and len(source_last) >= 8
                                       and target_last.startswith(source_last))
                if (first_matches and (last_matches or abbreviated_compound)) or abbreviated_given_and_last or fixed_width_surname:
                    matches.append(pitcher)
        if len(matches) != 1:
            return None
        return matches[0]

    for table in soup.select('table'):
        if table.caption is None:
            continue
        caption = table.caption.get_text(' ', strip=True)
        inning = re.fullmatch(r'(.+?)\s*[-\u2013\u2014]\s*(Top|Bottom)\s+of\s+(\d+)(?:st|nd|rd|th)', caption, re.I)
        if not inning:
            continue
        offense = _team_label(inning.group(1), teams)
        defense = opponents[offense]
        descriptions = []
        for row in table.select('tbody tr'):
            cells = row.find_all(['td', 'th'], recursive=False)
            if cells:
                descriptions.append(cells[0].get_text(' ', strip=True))
        key = (offense, inning.group(2).lower(), int(inning.group(3)))
        fingerprint = tuple(descriptions)
        if key in seen:
            if seen[key] != fingerprint:
                raise SourceError(f'Conflicting responsive play-by-play copies for {caption}.')
            continue
        seen[key] = fingerprint
        for description in descriptions:
            change = re.match(r'^(.+?)\s+to\s+p(?:\s+for\b|\.)', description, re.I)
            if change:
                candidate = change.group(1).strip()
                if not normalize_name(candidate):
                    # Sidearm can publish "/ to p for NAME." after a pitcher
                    # leaves. Preserve that uncertainty until another named
                    # substitution, rather than crediting a later HR to NAME.
                    outgoing = re.search(r'\bfor\s+(.+?)\.?$', description, re.I)
                    staff = [(team, pitcher_for_name(outgoing[1], team)) for team in teams] if outgoing else []
                    staff = [(team, pitcher) for team, pitcher in staff if pitcher is not None]
                    affected = {staff[0][0]} if len(staff) == 1 else needed
                    for changed_team in affected & needed:
                        current[changed_team] = None
                # A batted-ball description ending "out to p." is not a
                # substitution. Actual "to p for" changes must resolve.
                elif not re.search(r'\b(?:grounded|flied|lined|popped|out)\b', candidate, re.I):
                    changes = [(team, pitcher_for_name(candidate, team)) for team in teams]
                    changes = [(team, pitcher) for team, pitcher in changes if pitcher is not None]
                    if len(changes) != 1:
                        raise SourceError(f'Cannot attribute a pitching change for {candidate!r} to one pitching staff.')
                    changed_team, pitcher = changes[0]
                    if changed_team in needed:
                        current[changed_team] = pitcher
            if defense in needed and re.search(r'\bhomered\b', description, re.I):
                if re.search(r'\bno play\b', description, re.I):
                    continue
                if current[defense] is None:
                    raise SourceError(f'{defense}: home run follows an unidentified pitching change.')
                current[defense]['hr'] += 1
                attributed[defense] += 1
    for defense in needed:
        if attributed[defense] != expected[defense]:
            raise SourceError(f'{defense}: play-by-play attributes {attributed[defense]} HR allowed; opposing batting notes report {expected[defense]}.')


def parse_boxscore(html, *, teams, game_date=None, sport=None):
    """Parse HTML box score; teams maps canonical team names to exact aliases.

    Batting notes supply extra-base hits, stolen bases, CS, and HBP when those
    columns are absent. Table totals are checked before returning any records.
    PDF-only sources fail explicitly and remain visible in the coverage report.
    """
    if isinstance(html, bytes) and html.startswith(b'%PDF'):
        raise SourceError('PDF-only box scores require a manually verified JSON import; HTML adapter does not guess PDF columns.')
    soup = BeautifulSoup(html, 'html.parser')
    from .presto_boxscore import prepare_native_boxscore, validate_native_totals
    native = prepare_native_boxscore(soup, teams=teams, game_date=game_date, sport=sport)
    if sport is not None and native is None:
        if sport not in ('baseball', 'softball'):
            raise SourceError('Sport must be baseball or softball.')
        heading_text = ' '.join(tag.get_text(' ', strip=True) for tag in soup.select('title, h1'))
        if not re.search(rf'\b{sport}\b', heading_text, re.I):
            raise SourceError(f'Box score does not identify {sport}.')
    if game_date is not None and native is None:
        title = soup.title.get_text(' ', strip=True) if soup.title else ''
        matches = list(re.finditer(r'\b(\d{1,2})/(\d{1,2})/(\d{4})\b', title))
        for label in soup.select('dt'):
            if label.get_text(' ', strip=True).rstrip(':').lower() == 'date':
                value = label.find_next_sibling('dd')
                match = re.search(r'\b(\d{1,2})/(\d{1,2})/(\d{4})\b', value.get_text() if value else '')
                if match:
                    matches.append(match)
                elif value and value.get_text(' ', strip=True):
                    raise SourceError('Box score has an unsupported labeled game date.')
        if not matches:
            raise SourceError('Box score has no reliable game date.')
        try:
            dates = {dt.date(int(match.group(3)), int(match.group(1)), int(match.group(2))) for match in matches}
        except ValueError as exc:
            raise SourceError(f'Box score contains an impossible calendar date: {exc}') from exc
        if len(dates) != 1:
            raise SourceError(f'Box score title and labeled game dates disagree: {sorted(dates)}.')
        source_date = next(iter(dates))
        if source_date != game_date:
            raise SourceError(f'Box score date {source_date} differs from calendar date {game_date}.')
    output = {'hitting': {}, 'pitching': {}, 'totals': {}}
    explicit_pitching_hr = set()
    for table in soup.select('table'):
        if table.caption and re.search(r'\b(?:composite|season|cumulative)\b', table.caption.get_text(), re.I):
            continue
        headers = [cell.get_text(' ', strip=True).upper() for cell in table.select('thead tr:last-child th')]
        if ('AB' in headers or 'IP' in headers) and 'H' in headers and len(set(headers)) != len(headers):
            raise SourceError('Stat table contains duplicate column headers.')
        if {'AB', 'R', 'H', 'RBI', 'BB', 'SO'} <= set(headers):
            kind = 'hitting'
            columns = HITTING_COLUMNS
        elif {'IP', 'H', 'R', 'ER', 'BB', 'SO'} <= set(headers):
            kind = 'pitching'
            columns = PITCHING_COLUMNS
        else:
            continue
        caption = table.find('caption')
        heading = caption or table.find_previous(['h1', 'h2', 'h3', 'h4', 'h5'])
        if heading is None:
            raise SourceError('Stat table has no team label.')
        if re.search(r'\b(?:composite|season|cumulative)\b', heading.get_text(' ', strip=True), re.I):
            continue
        team = _team_label(heading.get_text(' ', strip=True), teams)
        if team in output[kind]:
            raise SourceError(f'Duplicate {kind} table for {team}.')
        index = {name: number for number, name in enumerate(headers)}
        if kind == 'pitching' and 'HR' in index:
            explicit_pitching_hr.add(team)
        name_index = next((index[name] for name in ('PLAYER', 'NAME', 'BATTERS', 'PITCHERS') if name in index), 0)
        records = []
        total_values = None
        for row in table.select('tbody tr, tfoot tr'):
            cells = row.find_all(['td', 'th'], recursive=False)
            if (kind == 'pitching' and len(cells) == 2 and name_index == 0 and len(headers) > 2
                    and headers[1] == 'IP' and re.fullmatch(r'Totals?:?', cells[0].get_text(' ', strip=True), re.I)):
                nested = cells[1].find_all(['td', 'th'], recursive=False)
                own_text = ''.join(str(value) for value in cells[1].find_all(string=True, recursive=False)).strip()
                if (not own_text and len(nested) == len(headers) - 2
                        and [cell.get('data-label', '').upper() for cell in nested] == headers[2:]):
                    # Some official school pages emit an unclosed empty IP
                    # total cell containing its following labeled siblings.
                    # Expand only this verified layout and keep IP blank.
                    empty_ip = BeautifulSoup('<td></td>', 'html.parser').td
                    cells = [cells[0], empty_ip, *nested]
            if len(cells) != len(headers):
                if not row.get_text(' ', strip=True):
                    continue
                raise SourceError(f'{team} {kind} row has fewer cells than the source header.')
            name_raw = cells[name_index].get_text(' ', strip=True)
            is_total = bool(re.fullmatch(r'Totals?:?', name_raw, re.I))
            record = {}
            for field, column in columns.items():
                if column not in index:
                    record[field] = 0
                    continue
                value = cells[index[column]].get_text(' ', strip=True)
                if is_total and value == '' and field == 'outs':
                    continue
                record[field] = parse_outs(value) if field == 'outs' else _number(value, f'{team} {column}')
            if is_total:
                total_values = {field: record[field] for field, column in columns.items() if column in index and field in record}
                continue
            first, last = _player_name(cells[name_index])
            record.update(first_name=first, last_name=last)
            if kind == 'pitching':
                decision = re.search(r'\(\s*(W|L|S|SV)\s*[,)]', name_raw, re.I)
                code = decision.group(1).upper() if decision else ''
                for flag, choices in {'win': {'W'}, 'loss': {'L'}, 'save_game': {'S', 'SV'}}.items():
                    record[flag] = code in choices
            records.append(record)
        if not records:
            raise SourceError(f'No {kind} rows in {team} table.')
        if kind == 'hitting':
            _notes_for_table(table, records)
            for record in records:
                if record['hits'] > record['ab'] or record['doubles'] + record['triples'] + record['hr'] > record['hits']:
                    raise SourceError(f'Impossible hitting totals for {record["first_name"]} {record["last_name"]}.')
        else:
            for record in records:
                if record['er'] > record['runs']:
                    raise SourceError(f'Earned runs exceed runs for {record["first_name"]} {record["last_name"]}.')
        if total_values is None:
            raise SourceError(f'{team} {kind} table has no independent totals row.')
        for field, expected in total_values.items():
            actual = sum(record[field] for record in records)
            if actual != expected:
                raise SourceError(f'{team} {kind} {field}: parsed {actual}, source total {expected}.')
        output[kind][team] = records
        output['totals'].setdefault(team, {})[kind] = total_values
    for name in teams:
        if name not in output['hitting'] or name not in output['pitching']:
            raise SourceError(f'Missing batting or pitching table for {name}.')
    _attribute_pitching_home_runs(soup, output, teams, explicit_pitching_hr)
    if len(teams) == 2:
        first, second = teams
        for offense, defense in [(first, second), (second, first)]:
            for field in ('runs', 'hits'):
                batting_total = sum(record[field] for record in output['hitting'][offense])
                pitching_total = sum(record[field] for record in output['pitching'][defense])
                if batting_total != pitching_total:
                    raise SourceError(f'{offense} batting {field} differ from {defense} pitching totals.')
    if native is not None:
        validate_native_totals(native, output)
    from .extra_statistics import merge_extra_statistics
    merge_extra_statistics(soup, output, teams)
    return output


def parse_season_totals(html, *, season, sport):
    """Read published conference cumulative team totals as an independent oracle."""
    soup = BeautifulSoup(html, 'html.parser')
    headings = ' '.join(tag.get_text(' ', strip=True) for tag in soup.select('title,h1,h2'))
    if not re.search(rf'\b{season}\b.*{sport}', headings, re.I):
        raise SourceError(f'Cumulative source does not identify {season} {sport}.')
    result = {'hitting': {}, 'pitching': {}}
    for table in soup.select('table'):
        caption = table.caption.get_text(' ', strip=True).lower() if table.caption else ''
        kind = 'hitting' if caption == 'overall batting stats' else 'pitching' if caption == 'overall pitching stats' else None
        if kind is None:
            continue
        headers = [cell.get_text(' ', strip=True).upper() for cell in table.select('thead tr:last-child th')]
        columns = HITTING_COLUMNS if kind == 'hitting' else PITCHING_COLUMNS
        required = {'TEAM', 'G', *columns.values()} - ({'CS', 'SB'} if kind == 'hitting' else {'HR'})
        if not required <= set(headers):
            raise SourceError(f'Missing required {kind} cumulative columns: {sorted(required - set(headers))}.')
        index = {column: number for number, column in enumerate(headers)}
        for row in table.select('tbody tr'):
            cells = row.find_all(['td', 'th'], recursive=False)
            if len(cells) != len(headers):
                raise SourceError('Cumulative row/header alignment changed.')
            name = cells[index['TEAM']].get_text(' ', strip=True)
            stats = {'games': _number(cells[index['G']].get_text(strip=True), 'games')}
            for field, column in columns.items():
                if column not in index:
                    continue
                value = cells[index[column]].get_text(' ', strip=True)
                if kind == 'pitching' and field == 'so' and re.fullmatch(r'\d+-\d+', value):
                    # Sidearm conference SO column includes strikeouts-looking.
                    value = value.split('-', 1)[0]
                stats[field] = parse_outs(value) if field == 'outs' else _number(value, f'{name} {column}')
            if kind == 'hitting' and 'SB-ATT' in index:
                value = cells[index['SB-ATT']].get_text(strip=True)
                match = re.fullmatch(r'(\d+)-(\d+)', value)
                if not match or int(match.group(1)) > int(match.group(2)):
                    raise SourceError(f'Invalid SB-ATT {value!r}.')
                stats['sb'] = int(match.group(1))
                stats['cs'] = int(match.group(2)) - int(match.group(1))
            if name in result[kind]:
                raise SourceError(f'Duplicate cumulative team {name}.')
            result[kind][name] = stats
    if not result['hitting'] or set(result['hitting']) != set(result['pitching']):
        raise SourceError('Cumulative source has incomplete batting/pitching team coverage.')
    return result
