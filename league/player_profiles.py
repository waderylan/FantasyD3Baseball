"""Season-checked public roster details; no fantasy ownership or game totals."""
import copy
import datetime as dt
import hashlib
import re
import json
from pathlib import Path
from decimal import Decimal
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from league.sources import (SourceError, _roster_name, canonical_url, fetch_source,
                            normalize_name, require_source_host, roster_season_matches,
                            school_source_hosts)


PROFILE_FIELDS = ('height_inches', 'weight_lbs', 'hometown', 'high_school', 'roster_position', 'bio')
_EMPTY = {'', '-', '--', '—', '–', 'n/a', 'na', 'none', 'not available'}
_STAFF = re.compile(r'\b(?:assistant|asst|coach|manager|mgr|staff)\b', re.I)


class ProfileSeasonMismatch(SourceError):
    """Roster metadata cannot come from the source's displayed season."""


def _text(value):
    return ' '.join(str(value or '').replace('\xa0', ' ').split())


def parse_height(value):
    """Normalize published feet/inches, inches or centimetres without guessing units."""
    value = _text(value).lower().replace('′', "'").replace('″', '"').replace('’', "'")
    if value in _EMPTY:
        return None
    match = re.fullmatch(r'(\d)\s*(?:\x27|ft\.?|feet|-)\s*(\d{1,2}(?:\.\d+)?)\s*(?:"|in\.?|inches)?', value)
    if match:
        feet, inches = map(Decimal, match.groups())
        if inches >= 12:
            raise SourceError(f'Invalid published height: {value!r}.')
        result = feet * 12 + inches
    else:
        match = re.fullmatch(r'(\d+(?:\.\d+)?)\s*(cm|in\.?|inches|")', value)
        if not match:
            raise SourceError(f'Unsupported published height: {value!r}.')
        amount, unit = match.groups()
        result = Decimal(amount) / Decimal('2.54') if unit == 'cm' else Decimal(amount)
    if not Decimal('36') <= result <= Decimal('100'):
        raise SourceError(f'Published height is outside supported bounds: {value!r}.')
    return str(result.quantize(Decimal('.01')))


def parse_weight(value):
    value = _text(value).lower()
    if value in _EMPTY:
        return None
    match = re.fullmatch(r'(\d+(?:\.\d+)?)\s*(lbs?\.?|pounds?|kg)?', value)
    if not match:
        raise SourceError(f'Unsupported published weight: {value!r}.')
    amount, unit = match.groups()
    result = Decimal(amount) * Decimal('2.20462262185') if unit == 'kg' else Decimal(amount)
    if not Decimal('50') <= result <= Decimal('500'):
        raise SourceError(f'Published weight is outside supported bounds: {value!r}.')
    return str(result.quantize(Decimal('.01')))


def _profile(raw, *, content, source_url, season):
    digest = hashlib.sha256(content if isinstance(content, bytes) else content.encode()).hexdigest()
    profile = {'source_url': canonical_url(source_url), 'source_sha256': digest, 'source_fields': {}}
    for field in PROFILE_FIELDS:
        value = raw.get(field, '')
        if field == 'bio':
            value = '\n\n'.join(_text(paragraph) for paragraph in str(value).split('\n') if _text(paragraph))
        else:
            value = _text(value)
        if value.lower() in _EMPTY:
            continue
        original = value
        if field in {'height_inches', 'weight_lbs'}:
            try:
                value = parse_height(value) if field == 'height_inches' else parse_weight(value)
            except SourceError as exc:
                profile.setdefault('_warnings', []).append({'field': field, 'raw_value': original, 'error': str(exc)})
                continue
        elif field == 'roster_position':
            if _STAFF.search(value):
                raise SourceError('A roster profile identifies a staff role instead of an athlete.')
            if len(value) > 80:
                raise SourceError('Published roster position is too long.')
        elif field in {'hometown', 'high_school'} and len(value) > 200:
            raise SourceError(f'Published {field.replace("_", " ")} is too long.')
        elif field == 'bio' and len(value) > 100_000:
            raise SourceError('Published biography is too long.')
        if value is not None:
            profile[field] = value
            profile['source_fields'][field] = {'source_url': profile['source_url'], 'source_sha256': digest,
                                               'season': season, 'raw_value': original}
    return profile


def _name(record):
    return f"{record['first_name']} {record['last_name']}"


def _identity(anchor, *, source_url, cell=None):
    first, last = _roster_name(anchor, cell=cell)
    href = urljoin(source_url, anchor.get('href', '')) if anchor.get('href') else ''
    return urlsplit(href).path.rstrip('/').split('/')[-1] if href else '', normalize_name(f'{first} {last}')


def _find_record(anchor, records, *, source_url, cell=None):
    source_id, name = _identity(anchor, source_url=source_url, cell=cell)
    matches = [record for record in records if (source_id and str(record.get('source_id')) == source_id)
               or (not record.get('source_id') and normalize_name(_name(record)) == name)]
    if not matches:
        return None
    if len(matches) != 1 or normalize_name(_name(matches[0])) != name:
        raise SourceError('Profile source ID and athlete name disagree with the validated roster.')
    return matches[0]


def _node_text(row, selector):
    node = row.select_one(selector)
    return _value_cell(node).get_text(' ', strip=True) if node else ''


def _value_cell(cell):
    """Remove responsive field labels while retaining the published value."""
    value = copy.copy(cell)
    for label in value.select('.label'):
        label.decompose()
    return value


def _roster_headers(table):
    return [re.sub('[^a-z]', '', node.get_text(' ', strip=True).lower())
            for node in table.select('thead tr:last-child th')]


def _school_cell_fields(cell, header):
    """Read only explicitly named hometown/high-school parts, never a previous college."""
    # Presto repeats responsive column labels inside cells. They are labels,
    # not part of the athlete's hometown or school name.
    value_cell = _value_cell(cell)
    text = _text(value_cell.get_text(' ', strip=True))
    result = {}
    aliases = {'hometown': 'hometown', 'highschool': 'high_school', 'hs': 'high_school'}
    normalized = re.sub('[^a-z]', '', header.lower())
    if normalized in aliases:
        return {aliases[normalized]: text}
    components = [re.sub('[^a-z]', '', part.lower()) for part in header.split('/')]
    # A combined column needs its own explicit high-school label. A generic
    # "Hometown / Last School" or "Previous School" cannot establish this fact.
    if 'highschool' not in components and 'hs' not in components:
        return result
    for field, selector in [('hometown', '.sidearm-roster-player-hometown, .player_hometown, [data-field="hometown"]'),
                            ('high_school', '.sidearm-roster-player-highschool, .player_highschool, [data-field="highschool"]')]:
        node = value_cell.select_one(selector)
        if node:
            result[field] = node.get_text(' ', strip=True)
    # Match each standalone separator without consuming its surrounding
    # whitespace: leading, trailing, and adjacent empty cells keep their slots.
    parts = re.split(r'(?<!\S)/(?!\S)', text)
    if len(parts) > 1:
        for index, component in enumerate(components):
            if component in aliases and index < len(parts):
                result.setdefault(aliases[component], parts[index].strip())
    return result


def parse_roster_profiles(content, *, source_url, season, sport, records):
    """Attach explicit optional fields to already validated roster identities."""
    soup = BeautifulSoup(content, 'html.parser')
    if not roster_season_matches(soup, season=season, sport=sport):
        raise ProfileSeasonMismatch(f'The profile source does not identify a {season} {sport} roster.')
    output = copy.deepcopy(records)
    raw_by_id = {}
    school_headers = []
    for table in soup.select('table'):
        headers = _roster_headers(table)
        if any(key in {'name', 'fullname', 'player'} for key in headers) and any(key in {'pos', 'position', 'positions'} for key in headers):
            school_headers.extend(key for key in headers if 'school' in key or key == 'hs')
    previous_school_only = bool(school_headers) and not any('highschool' in key or key == 'hs' for key in school_headers)
    combined_previous_school = any('highschool' in key and ('previousschool' in key or 'prevschool' in key or 'lastschool' in key)
                                   for key in school_headers)
    for card in soup.select('li.sidearm-roster-player'):
        anchor = card.select_one('.sidearm-roster-player-name a[href]')
        if anchor is None:
            continue
        record = _find_record(anchor, output, source_url=source_url)
        if record is None:
            continue
        position = card.select_one('.sidearm-roster-player-position-long-short')
        if position is None:
            position = card.select_one('.sidearm-roster-player-position > .text-bold')
        raw_by_id[id(record)] = {
            'height_inches': _node_text(card, '.sidearm-roster-player-height'),
            'weight_lbs': _node_text(card, '.sidearm-roster-player-weight'),
            'hometown': _node_text(card, '.sidearm-roster-player-hometown'),
            'high_school': '' if previous_school_only or combined_previous_school else _node_text(card, '.sidearm-roster-player-highschool'),
            'roster_position': position.get_text(' ', strip=True) if position else '',
        }
    aliases = {'height_inches': {'ht', 'height'}, 'weight_lbs': {'wt', 'weight'},
               'hometown': {'hometown'},
               'high_school': {'highschool', 'hs'},
               'roster_position': {'pos', 'position', 'positions'}}
    for table in soup.select('table'):
        header_nodes = table.select('thead tr:last-child th')
        headers = _roster_headers(table)
        name_index = next((i for i, key in enumerate(headers) if key in {'name', 'fullname', 'player'}), None)
        if name_index is None or not any(key in aliases['roster_position'] for key in headers):
            continue
        for row in table.select('tbody tr'):
            cells = row.find_all(['td', 'th'], recursive=False)
            if len(cells) <= name_index:
                continue
            anchor = next((link for link in cells[name_index].find_all('a', href=True)
                           if link.get_text(' ', strip=True)), cells[name_index])
            record = _find_record(anchor, output, source_url=source_url, cell=cells[name_index])
            if record is None:
                continue
            raw = raw_by_id.setdefault(id(record), {})
            for field, labels in aliases.items():
                index = next((i for i, key in enumerate(headers) if key in labels), None)
                if index is not None and index < len(cells) and not raw.get(field):
                    value = _value_cell(cells[index]).get_text(' ', strip=True)
                    if field in {'hometown', 'high_school'}:
                        value = _school_cell_fields(cells[index], header_nodes[index].get_text(' ', strip=True)).get(field, '')
                    raw[field] = value
            for index, header in enumerate(headers):
                if index >= len(cells) or not ('highschool' in header or header == 'hs'):
                    continue
                for field, value in _school_cell_fields(cells[index], header_nodes[index].get_text(' ', strip=True)).items():
                    if not raw.get(field):
                        raw[field] = value
            combined = next((i for i, key in enumerate(headers) if key in {'htwt', 'heightweight'}), None)
            if combined is not None and combined < len(cells):
                pair = _value_cell(cells[combined]).get_text(' ', strip=True).split('/')
                if len(pair) == 2:
                    if not raw.get('height_inches'):
                        raw['height_inches'] = pair[0].strip()
                    if not raw.get('weight_lbs'):
                        raw['weight_lbs'] = pair[1].strip()
    for record in output:
        raw = raw_by_id.get(id(record))
        if raw:
            record['profile'] = _profile(raw, content=content, source_url=source_url, season=season)
    return output


def parse_biography_profile(content, *, source_url, season, sport, player_name, source_id):
    """Current measurements and bio require the requested roster year, not an archive link."""
    if sport not in {'baseball', 'softball'}:
        raise SourceError('Biography sport must be baseball or softball.')
    soup = BeautifulSoup(content, 'html.parser')
    roster_heading = any(re.search(r'\b(?:baseball|softball)\s+roster\b', node.get_text(' ', strip=True), re.I)
                         for node in soup.select('title,h1,h2,table caption'))
    if roster_heading and not roster_season_matches(soup, season=season, sport=sport):
        raise SourceError('Biography has a conflicting explicit roster season or sport.')
    # Presto publishes the year as structured canonical and active biography
    # navigation rather than a roster heading. Both must pin the same athlete,
    # sport and academic year as the link on the verified primary roster.
    presto_path = f'/sports/{"bsb" if sport == "baseball" else "sball"}/{season-1}-{str(season)[-2:]}/bios/{source_id}'
    canonical = soup.select_one('link[rel="canonical"][href]')
    bio_tab = soup.select_one('.bio-wrap #bio-tab[href]')
    presto = bool(soup.select_one('.bio-wrap') and canonical and bio_tab
                  and urlsplit(canonical['href']).path == presto_path
                  and urlsplit(urljoin(source_url, bio_tab['href'])).path == presto_path
                  and urlsplit(source_url).path == presto_path)
    if presto:
        require_source_host(canonical['href'], school_source_hosts(source_url))
        require_source_host(urljoin(source_url, bio_tab['href']), school_source_hosts(source_url))
    if not presto and not roster_season_matches(soup, season=season, sport=sport):
        raise SourceError(f'Biography does not identify the requested {season} {sport} roster.')
    names = soup.select('.sidearm-roster-player-heading .sidearm-roster-player-name')
    if not names:
        names = soup.select('.player-bio h1, .bio-wrap h1, h1.player-name')
    if not names or {normalize_name(node.get_text(' ', strip=True)) for node in names} != {normalize_name(player_name)}:
        raise SourceError('Biography athlete name does not match the requested roster identity.')
    # A redirect to another athlete may retain a stale name elsewhere in navigation.
    linked_ids = {urlsplit(node.get('value', '')).path.rstrip('/').split('/')[-1]
                  for node in soup.select('select option[selected]') if '/roster/' in node.get('value', '')}
    if linked_ids and str(source_id) not in linked_ids:
        raise SourceError('Biography selected athlete ID disagrees with the linked roster identity.')
    raw = {}
    labels = {'height': 'height_inches', 'ht.': 'height_inches', 'weight': 'weight_lbs', 'wt.': 'weight_lbs',
              'hometown': 'hometown', 'home town': 'hometown', 'high school': 'high_school', 'highschool': 'high_school',
              'h.s.': 'high_school', 'hs': 'high_school', 'position': 'roster_position', 'pos.': 'roster_position'}
    for label in soup.select('.sidearm-roster-player-fields .sidearm-roster-player-field-label, .sidearm-roster-player-fields dt, .bio-wrap .bio-card dt'):
        key = label.get_text(' ', strip=True).lower().rstrip(':')
        sibling = label.find_next_sibling()
        value = sibling.get_text(' ', strip=True) if sibling else ''
        if key in labels:
            raw[labels[key]] = value
        elif sibling is not None and ('high school' in key or 'highschool' in key):
            raw.update(_school_cell_fields(sibling, key))
        elif key in {'ht./wt.', 'ht/wt', 'height/weight'}:
            pair = value.split('/')
            if len(pair) == 2:
                raw['height_inches'], raw['weight_lbs'] = pair
    bio = soup.select_one('#sidearm-roster-player-bio, .sidearm-roster-player-bio, .player-bio .biography, .bio-wrap .biography, .bio-wrap #bio')
    if bio:
        for node in bio.select('script,style,button,.sidearm-roster-player-bio-button,h1,h2,h3,h4,h5,h6'):
            node.decompose()
        paragraphs = bio.select('p,li')
        raw['bio'] = '\n\n'.join(node.get_text(' ', strip=True) for node in paragraphs) if paragraphs else bio.get_text(' ', strip=True)
        raw['bio'] = re.sub(r'^Biography\s*', '', raw['bio'])
    return _profile(raw, content=content, source_url=source_url, season=season)


def _stamp_retrieval(profile, *, capture_dir, requested_url):
    """Use the captured response's wall time, including when replaying old HTML."""
    if not capture_dir:
        return
    root = Path(capture_dir)
    index = root / ('url-' + hashlib.sha256(canonical_url(requested_url).encode()).hexdigest() + '.index.json')
    if not index.exists():
        return
    pointer = json.loads(index.read_text(encoding='utf-8'))
    filename = pointer.get('metadata', '')
    if not filename or Path(filename).name != filename:
        raise SourceError('Invalid profile source cache metadata path.')
    metadata = json.loads((root / filename).read_text(encoding='utf-8'))
    if metadata.get('sha256') != profile['source_sha256']:
        raise SourceError('Profile source cache evidence changed during extraction.')
    fetched_at = metadata.get('fetched_at')
    try:
        timestamp = dt.datetime.fromisoformat(fetched_at)
    except (TypeError, ValueError) as exc:
        raise SourceError('Invalid captured profile retrieval time.') from exc
    if timestamp.utcoffset() is None:
        raise SourceError('Captured profile retrieval time needs a timezone.')
    profile['retrieved_at'] = fetched_at
    for evidence in profile['source_fields'].values():
        evidence['retrieved_at'] = fetched_at


def enrich_roster_profiles(content, records, *, source_url, season, sport, include_bios=False,
                           capture_dir=None, refresh=False, bio_limit=None):
    output = parse_roster_profiles(content, source_url=source_url, season=season, sport=sport, records=records)
    warnings = []
    bio_requests = 0
    for record in output:
        if record.get('profile'):
            _stamp_retrieval(record['profile'], capture_dir=capture_dir, requested_url=source_url)
        for warning in record.get('profile', {}).pop('_warnings', []):
            warnings.append({'player': _name(record), 'source_id': record.get('source_id', ''),
                             'source_url': source_url, **warning})
        if not include_bios or not record.get('source_url'):
            continue
        if bio_limit is not None and bio_requests >= bio_limit:
            continue
        bio_requests += 1
        bio_url = record['source_url']
        try:
            require_source_host(bio_url, school_source_hosts(source_url))
            bio = fetch_source(bio_url, capture_dir=capture_dir, refresh=refresh,
                               expected_hosts=school_source_hosts(source_url))
            profile = parse_biography_profile(bio, source_url=bio_url, season=season, sport=sport,
                                              player_name=_name(record), source_id=record.get('source_id', ''))
            _stamp_retrieval(profile, capture_dir=capture_dir, requested_url=bio_url)
            for warning in profile.pop('_warnings', []):
                warnings.append({'player': _name(record), 'source_id': record.get('source_id', ''),
                                 'source_url': bio_url, **warning})
            # Roster list fields are the primary season facts. A bio supplements only omissions.
            previous = record.get('profile', {})
            for field in PROFILE_FIELDS:
                if previous.get(field) not in (None, ''):
                    profile[field] = previous[field]
                    profile['source_fields'][field] = previous['source_fields'][field]
            record['profile'] = profile
        except SourceError as exc:
            warnings.append({'player': _name(record), 'source_id': record.get('source_id', ''),
                             'source_url': bio_url, 'error': str(exc)})
    return {'records': output, 'warnings': warnings, 'biography_requests': bio_requests,
            'biographies_unrequested': sum(bool(record.get('source_url')) for record in output) - bio_requests,
            'counts': {field: sum(record.get('profile', {}).get(field) not in (None, '') for record in output)
                       for field in PROFILE_FIELDS}}
