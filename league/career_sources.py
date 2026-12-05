"""Official biography career sources, with explicit athlete/year evidence."""
import hashlib
import json
import re
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup
from django.utils import timezone

from fantasy_baseball import clock
from .extra_statistics import HITTING_EXTRA_FIELDS, PITCHING_EXTRA_FIELDS, validate_optional_statistics
from .player_profiles import _stamp_retrieval, parse_biography_profile
from .player_statistics import HITTING_FIELDS, PITCHING_FIELDS, totals_from_raw
from .sources import SourceError, _player_name, canonical_url, fetch_source, match_name, parse_outs, require_source_host, school_source_hosts


SIDEARM_HITTING = {'ab': 'at_bats', 'runs': 'runs', 'hits': 'hits', 'doubles': 'doubles', 'triples': 'triples',
    'hr': 'home_runs', 'rbi': 'runs_batted_in', 'bb': 'walks', 'so': 'strikeouts', 'hbp': 'hit_by_pitch',
    'sb': 'stolen_bases', 'cs': 'caught_stealing', 'sac_flies': 'sacrifice_flies', 'sac_bunts': 'sacrifice_hits',
    'strikeouts_looking': 'strikeouts_looking', 'grounded_into_double_plays': 'grounded_into_double_play'}
SIDEARM_PITCHING = {'outs': 'innings_pitched', 'hits': 'hits_allowed', 'runs': 'runs_allowed', 'er': 'earned_runs_allowed',
    'bb': 'walks_allowed', 'so': 'strikeouts', 'hr': 'homeruns_allowed', 'win': 'wins', 'loss': 'losses', 'save_game': 'saves',
    'games': 'appearances', 'games_started': 'games_started', 'batters_faced': 'batters_faced', 'hit_batters': 'hit_by_pitch',
    'intentional_walks': 'intentional_walks', 'wild_pitches': 'wild_pitches', 'balks': 'balks',
    'groundouts': 'groundouts', 'flyouts': 'flyouts', 'pitches': 'pitches', 'strikes': 'strikes'}
FIELDING = {'putouts': 'putouts', 'assists': 'assists', 'errors': 'errors', 'passed_balls': 'passed_balls',
    'catchers_interference': 'catchers_interference', 'stolen_bases_against': 'stolen_bases_against',
    'caught_stealing_by': 'caught_stealing_by', 'total_chances': 'total_chances'}
RATES = {'average': ('avg', 1), 'obp': ('onbase_percentage', 1), 'slugging': ('slugging_percentage', 4),
         'era': ('earned_run_average', 10000), 'whip': ('whip', 10000)}


def _json(content):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise SourceError('Career source repeats a JSON key.')
            result[key] = value
        return result
    def constant(value):
        raise SourceError('Career source contains a nonfinite JSON number.')
    return json.loads(content, object_pairs_hook=pairs, parse_constant=constant)


def _integer(value, label):
    if value is None or value == '' or str(value).strip() in ('-', '--', '—'):
        return None
    if type(value) is bool or not re.fullmatch(r'\d+', str(value).strip()):
        raise SourceError(f'Invalid published career {label}: {value!r}.')
    value = int(value)
    if value > 100000:
        raise SourceError(f'Published career {label} exceeds the supported range.')
    return value


def _rate(value, label, maximum):
    if value is None or str(value).strip() in ('', '-', '--', '—'):
        return None
    try:
        value = Decimal(str(value))
    except InvalidOperation as exc:
        raise SourceError(f'Invalid published career rate {label}.') from exc
    if not value.is_finite() or not 0 <= value <= maximum:
        raise SourceError(f'Invalid published career rate {label}.')
    return str(value)


def _validate(totals, kind, sport):
    for key, value in totals.items():
        if key != 'published_rates' and value is not None:
            _integer(value, key)
    if kind == 'hitting':
        if totals.get('hits') is not None and totals.get('ab') is not None and totals['hits'] > totals['ab']:
            raise SourceError('Career hits exceed at-bats.')
        if all(totals.get(key) is not None for key in ('hits', 'doubles', 'triples', 'hr')):
            if totals['doubles'] + totals['triples'] + totals['hr'] > totals['hits']:
                raise SourceError('Career extra-base hits exceed hits.')
    elif totals.get('er') is not None and totals.get('runs') is not None and totals['er'] > totals['runs']:
        raise SourceError('Career earned runs exceed runs.')
    if totals.get('games_started') is not None and totals.get('games') is not None and totals['games_started'] > totals['games']:
        raise SourceError('Career starts exceed appearances.')
    known = {key: value for key, value in totals.items() if value is not None}
    try:
        validate_optional_statistics(known, pitching=kind == 'pitching')
        calculated = totals_from_raw(totals, kind, sport=sport)
    except ValueError as exc:
        raise SourceError(str(exc)) from exc
    rates = totals.get('published_rates', {})
    if not isinstance(rates, dict) or set(rates) - {'average', 'obp', 'slugging', 'era', 'whip'}:
        raise SourceError('Annual summary has unsupported published rates.')
    for metric, raw in rates.items():
        value = _rate(raw, metric, {'average': 1, 'obp': 1, 'slugging': 4, 'era': 10000, 'whip': 10000}[metric])
        actual = calculated.get(metric)
        if value is not None and actual is not None and abs(actual - Decimal(value)) > Decimal('.011'):
            raise SourceError(f'Published career {metric} disagrees with the complete component totals.')
    return totals


def sidearm_identity(content, *, player):
    """Discover the endpoint and historical roster IDs from this exact biography."""
    soup = BeautifulSoup(content, 'html.parser')
    seasons = {}
    for node in soup.select('.sidearm-link-dropdown-link-stats-season[data-params]'):
        try:
            params = _json(node['data-params'])
        except (ValueError, TypeError) as exc:
            raise SourceError('Historical source controls contain malformed JSON.') from exc
        year, source_id = params.get('year'), params.get('rp_id')
        if (type(year) is not int or not 1900 <= year <= player.season or params.get('type') != 'stats'
                or params.get('path') != player.real_team.sport or not re.fullmatch(r'\d+', str(source_id))):
            raise SourceError('Historical source controls disagree with this athlete, sport or season.')
        if year in seasons and seasons[year] != params:
            raise SourceError('Historical source controls identify two athletes in one year.')
        seasons[year] = params
    if not seasons or str(seasons.get(player.season, {}).get('rp_id')) != player.source_id:
        raise SourceError('The biography has no matching current roster identity in its historical controls.')
    endpoints = set()
    for script in soup.select('script'):
        text = script.get_text()
        for match in re.finditer(r'\$\.getJSON\(\s*[\"\x27]([^\"\x27]+)[\"\x27]\s*,\s*\{\s*type\s*:\s*[\"\x27]career-stats[\"\x27]', text):
            endpoints.add(canonical_url(urljoin(player.source_url, match[1])))
    if len(endpoints) != 1:
        raise SourceError('The biography does not advertise one supported career statistics endpoint.')
    endpoint = next(iter(endpoints))
    require_source_host(endpoint, school_source_hosts(player.source_url))
    return endpoint, seasons


def parse_sidearm_career(content, *, player, identities):
    try:
        data = _json(content)
    except (ValueError, UnicodeError) as exc:
        raise SourceError('Career statistics endpoint did not return valid JSON.') from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise SourceError('Career statistics endpoint did not return annual records.')
    results = {}
    for year_text, annual in data.items():
        if not re.fullmatch(r'(?:19|20|21)\d{2}', year_text) or not isinstance(annual, dict):
            raise SourceError('Career statistics contains an invalid annual identity.')
        year = int(year_text)
        if year not in identities:
            raise SourceError('Career statistics year is absent from the verified biography controls.')
        first, last = _player_name(annual.get('name', ''))
        if match_name(first, last, [{'first_name': player.first_name, 'last_name': player.last_name}]) is None:
            raise SourceError('Annual career statistics identify another athlete.')
        innings = annual.get('scheduled_innings')
        if innings is not None and _integer(innings, 'scheduled innings') != (7 if player.real_team.sport == 'softball' else 9):
            raise SourceError('Annual career statistics disagree with the verified sport innings.')
        sections = annual.get('season_stats')
        if not isinstance(sections, dict):
            raise SourceError('Career annual record is missing its statistic sections.')
        packet = {'season': year, 'source_player_id': str(identities[year]['rp_id']), 'hitting': {}, 'pitching': {}, 'fielding': {},
                  'raw_data': annual, 'identity_evidence': {'season_params': identities[year]}}
        for kind, key, mapping in [('hitting', 'hitting_stats', SIDEARM_HITTING), ('pitching', 'pitching_stats', SIDEARM_PITCHING),
                                    ('fielding', 'fielding_stats', FIELDING)]:
            section = sections.get(key)
            if section in (None, {}):
                continue
            if not isinstance(section, dict):
                raise SourceError('Career statistic section must be an object.')
            totals = {}
            for field, source in mapping.items():
                if source in section:
                    value = section[source]
                    totals[field] = parse_outs(str(value)) if field == 'outs' and value is not None and str(value).strip() not in ('', '-', '--') else _integer(value, source)
            if kind == 'hitting':
                totals.update(games=_integer(annual.get('gp'), 'games'), games_started=_integer(annual.get('gs'), 'starts'))
                ci_key = next((key for key in ('reached_on_catchers_inteference', 'reached_on_catchers_interference') if key in section), None)
                required = ('ab', 'bb', 'hbp', 'sac_flies', 'sac_bunts')
                if ci_key and all(totals.get(field) is not None for field in required):
                    interference = _integer(section[ci_key], ci_key)
                    if interference is not None:
                        totals['plate_appearances'] = sum(totals[field] for field in required) + interference
                        packet['identity_evidence']['plate_appearance_basis'] = [SIDEARM_HITTING[field] for field in required] + [ci_key]
            if kind in ('hitting', 'pitching'):
                totals['published_rates'] = {metric: value for metric, (source, maximum) in RATES.items()
                    if source in section and (value := _rate(section[source], metric, maximum)) is not None}
                _validate(totals, kind, player.real_team.sport)
            packet[kind] = totals
        results[year] = packet
    return results


PRESTO_HITTING = {'GP': 'games', 'GS': 'games_started', 'AB': 'ab', 'R': 'runs', 'H': 'hits', 'RBI': 'rbi', 'BB': 'bb',
    '2B': 'doubles', '3B': 'triples', 'HR': 'hr', 'K': 'so', 'SO': 'so', 'HBP': 'hbp', 'SF': 'sac_flies', 'SH': 'sac_bunts',
    'HDP': 'grounded_into_double_plays', 'GDP': 'grounded_into_double_plays', 'PA': 'plate_appearances', 'SB': 'sb', 'CS': 'cs', 'TB': 'total_bases'}
PRESTO_PITCHING = {'APP': 'games', 'GP': 'games', 'GS': 'games_started', 'W': 'win', 'L': 'loss', 'SV': 'save_game', 'IP': 'outs',
    'H': 'hits', 'R': 'runs', 'ER': 'er', 'BB': 'bb', 'K': 'so', 'SO': 'so', 'HR': 'hr', 'BF': 'batters_faced', 'HBP': 'hit_batters',
    'WP': 'wild_pitches', 'BK': 'balks', 'NP': 'pitches', 'IBB': 'intentional_walks'}
PRESTO_FIELDING = {'PO': 'putouts', 'A': 'assists', 'E': 'errors', 'PB': 'passed_balls', 'CI': 'catchers_interference', 'TC': 'total_chances'}
PRESTO_RATES = {'AVG': ('average', 1), 'OBP': ('obp', 1), 'SLG': ('slugging', 4), 'ERA': ('era', 10000), 'WHIP': ('whip', 10000)}


def _merge_known(target, incoming):
    for key, value in incoming.items():
        if isinstance(value, dict):
            _merge_known(target.setdefault(key, {}), value)
        elif value is not None:
            if target.get(key) is not None and target[key] != value:
                raise SourceError(f'Published annual {key} values disagree between source tables.')
            target[key] = value
        else:
            target.setdefault(key, None)


def parse_presto_career(content, *, player):
    soup = BeautifulSoup(content, 'html.parser')
    results = {}
    found = False
    for table in soup.select('table'):
        caption = table.caption.get_text(' ', strip=True) if table.caption else ''
        match = re.fullmatch(r'Career Stats\s*-\s*(Hitting|Base Running|Pitching|Fielding)', caption, re.I)
        if not match:
            continue
        found = True
        section = match[1].lower()
        kind = 'hitting' if section in ('hitting', 'base running') else section
        columns = PRESTO_HITTING if kind == 'hitting' else PRESTO_PITCHING if kind == 'pitching' else PRESTO_FIELDING
        headers = [node.get_text(' ', strip=True).upper() for node in table.select('thead tr:last-child th')]
        if len(headers) != len(set(headers)):
            raise SourceError('Career table repeats statistic headers.')
        rows, total_values, seen_years = [], {}, set()
        for row in table.select('tbody tr'):
            cells = row.find_all(['th', 'td'], recursive=False)
            if len(cells) != len(headers):
                raise SourceError('Career table row does not align with its headers.')
            label = cells[0].get_text(' ', strip=True)
            is_total = label.lower() == 'total'
            year_match = re.fullmatch(r'((?:19|20|21)\d{2})-(\d{2})', label)
            if not is_total and not year_match:
                raise SourceError('Career table row has no explicit academic season.')
            if year_match and int(year_match[2]) != (int(year_match[1]) + 1) % 100:
                raise SourceError('Career table academic season range is invalid.')
            values = {}
            for index, header in enumerate(headers):
                if header in columns:
                    field = columns[header]
                    raw = cells[index].get_text(' ', strip=True)
                    values[field] = parse_outs(raw) if field == 'outs' and raw not in ('', '-', '--') else _integer(raw, header)
                elif header in PRESTO_RATES:
                    metric, maximum = PRESTO_RATES[header]
                    values.setdefault('published_rates', {})[metric] = _rate(cells[index].get_text(' ', strip=True), metric, maximum)
            if is_total:
                total_values = values
                continue
            year = int(year_match[1]) + 1
            if year > player.season:
                raise SourceError('Career table contains a season after the verified biography.')
            if year in seen_years:
                raise SourceError('Career table repeats an annual identity.')
            seen_years.add(year)
            anchor = cells[0].find('a', href=True)
            href = canonical_url(urljoin(player.source_url, anchor['href'])) if anchor else ''
            if not href:
                raise SourceError('Career annual row has no explicit historical player link.')
            if href:
                require_source_host(href, school_source_hosts(player.source_url))
                if f'/{year-1}-{str(year)[-2:]}/' not in urlsplit(href).path:
                    raise SourceError('Career source link disagrees with its displayed year.')
            packet = results.setdefault(year, {'season': year, 'source_player_id': '', 'hitting': {}, 'pitching': {}, 'fielding': {},
                'raw_data': {}, 'identity_evidence': {'career_row_url': href}})
            if href:
                if packet['identity_evidence'].get('career_row_url') != href:
                    raise SourceError('Career tables disagree about the athlete identity for the same year.')
                packet['source_player_id'] = urlsplit(href).path.rstrip('/').split('/')[-1]
            rows.append((packet, values))
        # A numeric career total can establish otherwise dashed annual values.
        # Unknowns remain unknown unless the subtraction has one solution.
        for key, value in total_values.items():
            if key == 'published_rates' or value is None:
                continue
            known = sum(stats[key] for packet, stats in rows if stats.get(key) is not None)
            missing = [stats for packet, stats in rows if stats.get(key) is None]
            if known > value:
                raise SourceError('Annual statistics exceed their published career total.')
            if len(missing) == 1:
                missing[0][key] = value - known
            elif missing and known == value:
                for stats in missing:
                    stats[key] = 0
        for packet, values in rows:
            packet['raw_data'][section] = values
            _merge_known(packet[kind], values)
    if not found:
        raise SourceError('The official biography has no supported career tables.')
    for packet in results.values():
        hitting = packet['hitting']
        # TB >= H; when TB-H is fully accounted for by known extra bases,
        # remaining extra-base-hit counts are independently established zero.
        if hitting.get('total_bases') is not None and hitting.get('hits') is not None:
            known_extra = sum((hitting.get(key) or 0) * weight for key, weight in [('doubles', 1), ('triples', 2), ('hr', 3)])
            residual = hitting['total_bases'] - hitting['hits'] - known_extra
            if residual < 0:
                raise SourceError('Published total bases disagree with extra-base hits.')
            if residual == 0:
                for key in ('doubles', 'triples', 'hr'):
                    if hitting.get(key) is None:
                        hitting[key] = 0
        if all(hitting.get(key) is not None for key in ('plate_appearances', 'ab', 'bb')):
            residual = hitting['plate_appearances'] - hitting['ab'] - hitting['bb']
            residual -= sum(hitting.get(key) or 0 for key in ('hbp', 'sac_flies', 'sac_bunts'))
            if residual < 0:
                raise SourceError('Published plate appearances disagree with batting components.')
            if residual == 0:
                for key in ('hbp', 'sac_flies', 'sac_bunts'):
                    if hitting.get(key) is None:
                        hitting[key] = 0
        for kind in ('hitting', 'pitching'):
            if packet[kind]:
                _validate(packet[kind], kind, player.real_team.sport)
    return results


def parse_sidearm_season(content, *, player, year):
    """Fallback to advertised per-year game tables and independently summed footers."""
    try:
        data = _json(content)
    except (ValueError, UnicodeError) as exc:
        raise SourceError('Annual player statistics endpoint did not return valid JSON.') from exc
    if not isinstance(data, dict) or not isinstance(data.get('current_stats'), str):
        raise SourceError('Annual player statistics has no current_stats tables.')
    soup = BeautifulSoup(data['current_stats'], 'html.parser')
    packet = {'season': year, 'source_player_id': '', 'hitting': {}, 'pitching': {}, 'fielding': {}, 'raw_data': data,
              'identity_evidence': {'annual_game_table_year': year}}
    found = False
    for table in soup.select('table'):
        caption = table.caption.get_text(' ', strip=True) if table.caption else ''
        match = re.fullmatch(r'(.+?)\s*-\s*(Hitting|Pitching|Fielding) Statistics', caption, re.I)
        if not match:
            continue
        first, last = _player_name(match[1])
        if match_name(first, last, [{'first_name': player.first_name, 'last_name': player.last_name}]) is None:
            raise SourceError('Annual statistic table identifies another athlete.')
        found = True
        kind = match[2].lower()
        mapping = PRESTO_HITTING if kind == 'hitting' else PRESTO_PITCHING if kind == 'pitching' else PRESTO_FIELDING
        headers = [node.get_text(' ', strip=True).upper() for node in table.select('thead tr:last-child th')]
        if len(headers) != len(set(headers)) or 'DATE' not in headers:
            raise SourceError('Annual game table headers are ambiguous.')
        rows = []
        for row in table.select('tbody tr'):
            cells = row.find_all(['td', 'th'], recursive=False)
            if len(cells) != len(headers):
                raise SourceError('Annual game row does not align with headers.')
            value = cells[headers.index('DATE')].get_text(' ', strip=True)
            date = next((dt for pattern in ('%m/%d/%Y', '%m/%d/%y', '%Y-%m-%d')
                if (dt := _parse_date(value, pattern)) is not None), None)
            if date is None or date.year != year:
                raise SourceError('Annual game row is outside the verified source year.')
            stats = {}
            for index, header in enumerate(headers):
                if header in mapping:
                    field, raw = mapping[header], cells[index].get_text(' ', strip=True)
                    stats[field] = parse_outs(raw) if field == 'outs' and raw not in ('', '-', '--') else _integer(raw, header)
            rows.append(stats)
        totals = {'games': len(rows)} if kind != 'fielding' else {}
        for field in set(mapping.values()):
            supplied = [row.get(field) for row in rows]
            if supplied and all(value is not None for value in supplied):
                totals[field] = sum(supplied)
        footer = table.select_one('tfoot tr')
        if footer is None:
            raise SourceError('Annual game table has no independent totals row.')
        cells = footer.find_all(['td', 'th'], recursive=False)
        # Sidearm footers use a leading colspan over Date/Opponent/W-L.
        expanded = []
        for cell in cells:
            span = int(cell.get('colspan', 1))
            expanded.extend([cell.get_text(' ', strip=True)] + [''] * (span - 1))
        if len(expanded) != len(headers):
            raise SourceError('Annual game totals do not align with headers.')
        for index, header in enumerate(headers):
            if header not in mapping:
                continue
            field, raw = mapping[header], expanded[index]
            value = parse_outs(raw) if field == 'outs' and raw not in ('', '-', '--') else _integer(raw, header)
            if value is not None and totals.get(field) is not None and totals[field] != value:
                raise SourceError('Annual player game rows disagree with their independently published total.')
            if value is not None:
                totals[field] = value
        if kind in ('hitting', 'pitching'):
            _validate(totals, kind, player.real_team.sport)
        _merge_known(packet[kind], totals)
    if not found:
        raise SourceError('Annual player statistics has no supported source tables.')
    return packet


def _parse_date(value, pattern):
    import datetime
    try:
        return datetime.datetime.strptime(value, pattern).date()
    except ValueError:
        return None


def collect_player_career(player, *, capture_dir, refresh=False, years=None):
    """Fetch only official advertised sources; return a completely validated report."""
    if not player.source_id or not player.source_url or not player.real_team.roster_url:
        raise SourceError('A verified roster biography and school source are required.')
    hosts = school_source_hosts(player.real_team.roster_url)
    require_source_host(player.source_url, hosts)
    bio = fetch_source(player.source_url, capture_dir=capture_dir, refresh=refresh, expected_hosts=hosts)
    parse_biography_profile(bio, source_url=player.source_url, season=player.season, sport=player.real_team.sport,
        player_name=f'{player.first_name} {player.last_name}', source_id=player.source_id)
    bio_digest = hashlib.sha256(bio).hexdigest()
    report = {'player_id': player.pk, 'bio_source_url': player.source_url, 'bio_sha256': bio_digest,
              'seasons': [], 'warnings': [], 'publisher': ''}
    if re.search(r'/sports/(?:bsb|sball)/\d{4}-\d{2}/bios/', urlsplit(player.source_url).path):
        report['publisher'] = 'presto'
        packets = parse_presto_career(bio, player=player)
        source_body, source_url = bio, player.source_url
        sources = {year: (source_body, source_url) for year in packets}
    else:
        report['publisher'] = 'sidearm'
        endpoint, identities = sidearm_identity(bio, player=player)
        source_url = canonical_url(endpoint + '?' + urlencode({'type': 'career-stats', 'rp_id': player.source_id, 'path': player.real_team.sport}))
        try:
            source_body = fetch_source(source_url, capture_dir=capture_dir, refresh=refresh, expected_hosts=hosts)
        except SourceError as exc:
            source_body = None
            report['warnings'].append({'source_url': source_url, 'error': str(exc), 'fallback': 'advertised annual player statistics'})
        packets = parse_sidearm_career(source_body, player=player, identities=identities) if source_body is not None else {}
        sources = {year: (source_body, source_url) for year in packets}
        desired = set(years) if years is not None else {year for year in identities if year < min(player.season, clock.current_year())}
        for year in sorted(desired - packets.keys()):
            if year not in identities:
                raise SourceError(f'The biography does not identify a {year} roster entry for this athlete.')
            params = identities[year]
            url = canonical_url(endpoint + '?' + urlencode(params))
            body = fetch_source(url, capture_dir=capture_dir, refresh=refresh, expected_hosts=hosts)
            packet = parse_sidearm_season(body, player=player, year=year)
            packet['source_player_id'] = str(params['rp_id'])
            packet['identity_evidence']['season_params'] = params
            packets[year], sources[year] = packet, (body, url)
    desired = set(years) if years is not None else set(packets)
    if desired - packets.keys():
        raise SourceError(f'No verified career rows for years {sorted(desired - packets.keys())}.')
    for year in sorted(desired):
        if year >= min(player.season, clock.current_year()):
            continue
        body, url = sources[year]
        packet = {**packets[year], 'publisher': report['publisher'], 'school_name': player.real_team.name,
            'source_url': url, 'source_sha256': hashlib.sha256(body).hexdigest(),
            'bio_source_url': player.source_url, 'bio_sha256': bio_digest, 'retrieved_at': timezone.now().isoformat()}
        stamp = {'source_sha256': packet['source_sha256'], 'source_fields': {}}
        _stamp_retrieval(stamp, capture_dir=capture_dir, requested_url=url)
        packet['retrieved_at'] = stamp.get('retrieved_at', packet['retrieved_at'])
        pitching = packet['pitching']
        pitches = pitching.get('pitches')
        if pitches is not None and (pitches < 3 * (pitching.get('so') or 0) or
                (pitching.get('batters_faced') is not None and pitching.get('bb') is not None and
                 pitches < pitching['batters_faced'] - pitching['bb'])):
            packet['identity_evidence']['pitch_tracking_warning'] = {'published': pitches,
                'reason': 'Annual pitch tracking is incomplete for the published workload.'}
            pitching['pitches'] = pitching['strikes'] = None
        report['seasons'].append(packet)
    from .career_storage import validate_player_career_report
    validate_player_career_report(player, report)
    return report
