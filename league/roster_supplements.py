"""Recover played-athlete identities from official season statistics links."""
import re
import hashlib
import json
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
from django.db import transaction

from league.models import Player, RealTeam
from league.roster_recovery import biography_position
from league.sources import SourceError, _split_full_name, canonical_url, fetch_source, normalize_name, require_source_host, school_source_hosts


def host(url):
    return (urlsplit(url).hostname or '').lower().removeprefix('www.')


class SupplementIdentityError(SourceError):
    """An unknown-position opt-in cannot waive contradictory identity evidence."""


def biography_season_identity(content, *, source_id, season, sport, player_name):
    """Read explicit Sidearm season selectors without executing source scripts."""
    soup = BeautifulSoup(content, 'html.parser')
    selectors = soup.select('a.sidearm-link-dropdown-link-stats-season[data-params]')
    if not selectors:
        return {'source_id': source_id}
    heading = soup.select_one('h2.sidearm-roster-player-heading .sidearm-roster-player-name')
    if heading is None or normalize_name(heading.get_text(' ', strip=True)) != normalize_name(player_name):
        raise SupplementIdentityError('Season selector biography does not match the linked athlete.')
    requested, linked, observed = set(), False, []
    for anchor in selectors:
        try:
            params = json.loads(anchor['data-params'])
        except (ValueError, TypeError) as exc:
            raise SupplementIdentityError('Invalid structured biography season selector.') from exc
        if not isinstance(params, dict) or params.get('type') != 'stats' or params.get('path') != sport:
            continue
        identifier, year = params.get('rp_id'), params.get('year')
        label = anchor.get_text(' ', strip=True)
        if type(identifier) is not int or identifier <= 0 or type(year) is not int:
            raise SupplementIdentityError('Biography season selector has an invalid year or athlete ID.')
        observed.append({'label': label, 'year': year, 'source_id': str(identifier)})
        linked |= str(identifier) == str(source_id)
        if label == str(season):
            if year != season:
                raise SupplementIdentityError('Requested biography season label disagrees with its structured year.')
            requested.add(str(identifier))
    if not linked or len(requested) != 1:
        raise SupplementIdentityError('Biography has no unique requested-season identity linked to the original athlete ID.')
    return {'source_id': requested.pop(), 'linked_source_id': source_id, 'selectors': observed,
            'biography_sha256': hashlib.sha256(content).hexdigest()}


def parse_stat_identities(content, *, source_url, season, sport, athletics_url):
    """Require requested season, played appearances and a same-school bio ID."""
    if sport not in {'baseball', 'softball'} or not host(athletics_url):
        raise SourceError('Season statistics must use the configured school athletics host and sport.')
    source_url = canonical_url(source_url)
    expected_hosts = school_source_hosts(athletics_url)
    require_source_host(source_url, expected_hosts)
    soup = BeautifulSoup(content, 'html.parser')
    headings = [tag.get_text(' ', strip=True) for tag in soup.select('title,h1,h2')]
    relevant = [text for text in headings if re.search(rf'\b{sport}\b', text, re.I)
                and re.search(r'\b(?:statistics|stats)\b', text, re.I)]
    years = {int(value) for text in relevant for value in re.findall(r'\b(?:19|20|21|22)\d\d\b', text)}
    if years != {season}:
        raise SourceError(f'The statistics source does not identify only the requested {season} {sport} season.')
    identities = {}
    unresolved = []
    recognized = 0
    for table in soup.find_all('table'):
        header = table.find('thead')
        if header is None:
            continue
        header_rows = header.find_all('tr')
        if not header_rows:
            continue
        columns = [cell.get_text(' ', strip=True).upper() for cell in header_rows[-1].find_all(['td', 'th'], recursive=False)]
        appearance_column = next((column for column in ('GP-GS', 'APP-GS', 'GP', 'APP') if column in columns), None)
        if appearance_column is None or 'PLAYER' not in columns or not ({'AB', 'H'} <= set(columns) or 'IP' in columns):
            continue
        recognized += 1
        for row in table.select('tbody tr'):
            cells = row.find_all(['td', 'th'], recursive=False)
            if len(cells) != len(columns):
                raise SourceError('Season statistics player row does not align with its column headers.')
            name_cell = cells[columns.index('PLAYER')]
            text = name_cell.get_text(' ', strip=True)
            if re.fullmatch(r'(?:Totals?|Opponents)', text, re.I):
                continue
            appearance = cells[columns.index(appearance_column)].get_text(' ', strip=True)
            if not re.fullmatch(r'\d+(?:-\d+)?', appearance):
                raise SourceError(f'Invalid appearance total for statistics row {text!r}.')
            appearances = int(appearance.split('-')[0])
            if not appearances:
                continue
            links = []
            for anchor in row.select('a[href]'):
                url = urljoin(source_url, anchor['href'])
                path = re.fullmatch(rf'/sports/{sport}/roster/[^/]+/(\d+)/?', urlsplit(url).path)
                if path:
                    try:
                        url = canonical_url(url)
                        require_source_host(url, expected_hosts)
                    except SourceError:
                        continue
                    links.append((path[1], url))
            links = list(dict.fromkeys(links))
            name_anchor = name_cell.select_one('a[data-player-id]') or name_cell.select_one('a')
            if name_anchor:
                name = name_anchor.get_text(' ', strip=True)
            else:
                clone = BeautifulSoup(str(name_cell), 'html.parser')
                for decoration in clone.select('button,.mobile-jersey-number,.sr-only,.visually-hidden'):
                    decoration.decompose()
                name = clone.get_text(' ', strip=True)
            try:
                first, last = _split_full_name(name)
            except SourceError:
                unresolved.append({'name': name, 'reason': 'No complete statistics name.'})
                continue
            if len(normalize_name(first)) < 2 or len(normalize_name(last)) < 2 or first.endswith('.'):
                unresolved.append({'name': name, 'reason': 'Statistics name is abbreviated.'})
                continue
            if len(links) != 1 or (name_anchor and name_anchor.get('data-player-id') and name_anchor['data-player-id'] != links[0][0]):
                unresolved.append({'name': name, 'reason': 'No unique consistent same-school roster biography ID.'})
                continue
            source_id, bio_url = links[0]
            display = {'first_name': first, 'last_name': last}
            if source_id in identities:
                if display not in identities[source_id]['display_names']:
                    identities[source_id]['display_names'].append(display)
                identities[source_id]['appearances'] = max(appearances, identities[source_id]['appearances'])
            else:
                identities[source_id] = {**display, 'season': season, 'source_id': source_id, 'source_url': bio_url,
                                         'statistics_url': canonical_url(source_url), 'appearances': appearances,
                                         'display_names': [display]}
    if not recognized:
        raise SourceError('Unsupported statistics layout: no player appearance and linked biography tables.')
    return {'identities': list(identities.values()), 'unresolved_rows': unresolved}


def discover_stat_identities(team, *, season, capture_dir=None, refresh=False):
    parsed = urlsplit(team.roster_url.format(season=season))
    if parsed.scheme not in {'http', 'https'} or not parsed.hostname:
        raise SourceError('Program has no configured official athletics roster URL.')
    authorities = [parsed.netloc]
    if parsed.hostname.startswith('www.'):
        authorities.append(parsed.netloc[4:])
    authorities.extend(sorted(school_source_hosts(team.roster_url) - {host(team.roster_url)}))
    candidates = [f'{parsed.scheme}://{authority}/sports/{team.sport}/{suffix}'
                  for suffix in (f'stats/{season}', f'stats?year={season}', 'stats')
                  for authority in dict.fromkeys(authorities)]
    failures = []
    for url in candidates:
        try:
            content = fetch_source(url, capture_dir=capture_dir, refresh=refresh, expected_hosts=school_source_hosts(team.roster_url))
            result = parse_stat_identities(content, source_url=url, season=season, sport=team.sport, athletics_url=team.roster_url)
            return {**result, 'url': url, 'sha256': hashlib.sha256(content).hexdigest(), 'source_failures': failures}
        except SourceError as exc:
            failures.append({'url': url, 'error': str(exc)})
    raise SourceError(f'No verified {season} {team.sport} statistics source: {failures}')


def supplement_records(team, identities, *, season, capture_dir=None, refresh=False, allow_unknown_positions=False):
    """Prepare additions and safe UNK enrichment; never rename verified athletes."""
    prepared, evidence, aliases = [], [], []
    existing = {player.source_id: player for player in Player.objects.filter(real_team=team, season=season).exclude(source_id='')}
    for identity in identities:
        player = existing.get(identity['source_id'])
        if player:
            for name in identity['display_names']:
                if (normalize_name(name['first_name']), normalize_name(name['last_name'])) != (normalize_name(player.first_name), normalize_name(player.last_name)):
                    aliases.append({'source_id': player.source_id, 'canonical_first_name': player.first_name,
                                    'canonical_last_name': player.last_name, 'statistics_url': identity['statistics_url'], **name})
            if player.position != 'UNK':
                continue
        record = {key: identity[key] for key in ('first_name', 'last_name', 'season', 'source_id', 'source_url')}
        record.update(position='UNK', photo_url='')
        proof = {'source_id': identity['source_id'], 'statistics_url': identity['statistics_url'],
                 'biography_url': identity['source_url'], 'appearances': identity['appearances']}
        staff = False
        try:
            bio = fetch_source(identity['source_url'], capture_dir=capture_dir, refresh=refresh, expected_hosts=school_source_hosts(team.roster_url))
            mapping = biography_season_identity(bio, source_id=identity['source_id'], season=season,
                sport=team.sport, player_name=f'{identity["first_name"]} {identity["last_name"]}')
            proof['season_identity'] = mapping
            record['source_id'] = mapping['source_id']
            canonical_player = existing.get(record['source_id'])
            if player and canonical_player and player.pk != canonical_player.pk:
                raise SupplementIdentityError('Linked and requested-season IDs belong to different existing athletes.')
            player = canonical_player or player
            if player and player.position != 'UNK':
                evidence.append({**proof, 'result': 'retained_existing_season_identity'})
                continue
            position = biography_position(bio, source_url=identity['source_url'], season=season, sport=team.sport,
                                          player_name=f'{identity["first_name"]} {identity["last_name"]}')
            staff = position['role'] != 'player'
            if staff:
                raise SourceError('Linked statistics biography identifies a staff role.')
            record['position'] = position['position']
            photo = BeautifulSoup(bio, 'html.parser').select_one('.sidearm-roster-player-image img')
            image = (photo.get('data-src') or photo.get('src')) if photo else ''
            if image:
                try:
                    record['photo_url'] = canonical_url(urljoin(identity['source_url'], image))
                except SourceError as exc:
                    proof['photo_error'] = str(exc)
            proof['position_source'] = position
        except SourceError as exc:
            if staff or isinstance(exc, SupplementIdentityError):
                raise
            proof['position_error'] = str(exc)
            if not allow_unknown_positions:
                raise SourceError(f'{identity["first_name"]} {identity["last_name"]}: position not verified; explicit unknown-position opt-in required. {exc}') from exc
        if player:
            record.update(first_name=player.first_name, last_name=player.last_name)
            if record['position'] == 'UNK':
                evidence.append({**proof, 'result': 'retained_existing_unknown'})
                continue
        prepared.append(record)
        evidence.append({**proof, 'result': 'unknown_position' if record['position'] == 'UNK' else 'verified_position'})
    return {'records': prepared, 'provenance': evidence, 'alias_candidates': aliases}


@transaction.atomic
def store_supplements(team, records):
    team = RealTeam.objects.select_for_update().get(pk=team.pk)
    created = updated = 0
    for record in records:
        player = Player.objects.filter(real_team=team, season=record['season'], source_id=record['source_id']).first()
        if player is None:
            same_name = list(Player.objects.filter(real_team=team, season=record['season'],
                                                   first_name__iexact=record['first_name'], last_name__iexact=record['last_name']))
            if len(same_name) > 1 or (same_name and same_name[0].source_id):
                raise SourceError(f'{team.abbreviation} {record["season"]} {record["first_name"]} {record["last_name"]}: '
                                  f'statistics source ID {record["source_id"]} conflicts with existing IDs '
                                  f'{[row.source_id for row in same_name]}.')
            player = same_name[0] if same_name else None
        if player is None:
            player = Player(real_team=team, **record)
            player.full_clean()
            player.save()
            created += 1
        else:
            if not player.source_id:
                player.source_id, player.source_url = record['source_id'], record['source_url']
            if player.position == 'UNK' and record['position'] != 'UNK':
                player.position = record['position']
            if not player.photo_url and record['photo_url']:
                player.photo_url = record['photo_url']
            player.full_clean()
            player.save(update_fields=['source_id', 'source_url', 'position', 'photo_url'])
            updated += 1
    return {'created': created, 'updated': updated}
