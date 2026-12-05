"""Validated Presto conference schedule HTML with native fixture identities."""
import datetime as dt
import io
import re
from collections import Counter
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from .sources import SourceError, canonical_url, fetch_source, normalize_name, _time_key


MONTHS = {dt.date(2000, month, 1).strftime('%B').lower(): month for month in range(1, 13)}


def calendar_url(configured_url, season):
    return configured_url.format(season=season, academic_season=f'{season - 1}-{str(season)[-2:]}')


def _heading(soup, *, season, sport, kind):
    declared = set()
    for tag in soup.select('title, h1, h2'):
        text = tag.get_text(' ', strip=True)
        sports = set(re.findall(r'\b(?:baseball|softball)\b', text.lower()))
        if not sports or not re.search(rf'\b{kind}\b', text, re.I):
            continue
        if sports != {sport}:
            raise SourceError('Presto source headings disagree about the requested sport.')
        years = list(re.finditer(r'(?<!\d)(\d{4})(?:\s*[-\u2013\u2014/]\s*(\d{4}|\d{2}))?(?!\d)', text))
        if not years:
            continue
        if len(years) != 1:
            raise SourceError('Presto source has ambiguous season headings.')
        first, last = years[0].groups()
        year = int(first)
        if last:
            ending = int(last) if len(last) == 4 else year // 100 * 100 + int(last)
            if len(last) == 2 and ending <= year:
                ending += 100
            if ending != year + 1:
                raise SourceError('Presto academic-season heading is not one consecutive year.')
            year = ending
        declared.add(year)
    if declared != {season}:
        raise SourceError(f'Presto source does not establish {season} {sport} {kind}.')


def _event(row, *, season, sport, conference_slug, source_url):
    identity = row.get('data-event-id', '')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', identity):
        raise SourceError('Presto fixture has no valid native event ID.')
    date_block = row.find_parent(class_='section-event-date')
    month_block = row.find_parent(class_='section-event-month')
    if date_block is None or month_block is None:
        raise SourceError('Presto fixture is missing its month/day context.')
    months = [MONTHS[name.lower()] for name in month_block.get('class', []) if name.lower() in MONTHS]
    day = re.fullmatch(r'([A-Za-z]{3})\.?\s+(\d{1,2})', date_block.get('data-date', ''))
    if len(months) != 1 or not day:
        raise SourceError('Invalid Presto month/day context.')
    date = dt.date(season, months[0], int(day[2]))
    if day[1].lower() != date.strftime('%a').lower():
        raise SourceError('Presto fixture weekday conflicts with the requested year.')
    status_cell = row.select_one('td.status')
    if status_cell is None:
        raise SourceError('Presto fixture has no published status.')
    status_text = status_cell.get_text(' ', strip=True)
    status_key = status_text.lower()
    if re.match(r'^final\b', status_key):
        status = 'FINAL'
    elif re.match(r'^cancel[le]+d\b', status_key):
        status = 'CANCELLED'
    elif re.match(r'^(?:postponed|ppd)\b', status_key):
        status = 'POSTPONED'
    elif re.match(r'^(?:top|bottom|bot|mid|end)\s+(?:of\s+)?\d+(?:st|nd|rd|th)\b|^in progress\b', status_key):
        status = 'IN_PROGRESS'
    elif re.match(r'^(?:suspended|halted)\b', status_key):
        status = 'SUSPENDED'
    elif re.match(r'^(?:tba|tbd|\d{1,2}(?::\d\d)?\s*(?:am|pm))\b', status_key):
        status = 'UPCOMING'
    else:
        raise SourceError(f'Unsupported Presto fixture status {status_text!r}.')
    output = {'source_event_id': f'{conference_slug}:{sport}:presto:{identity}', 'date': date, 'sport': sport,
              'status': status, 'game_number': 1, 'source_url': canonical_url(source_url),
              'game_time': status_text if status == 'UPCOMING' else '', 'source_timezone': '', 'start_time_utc': None,
              'box_score_url': '', 'source_details': {'event_id': identity, 'publisher': 'presto', 'result_text': status_text,
              'neutral': 'neutral' in row.get('class', []), 'conference_game': 'conference' in row.get('class', [])}}
    for side, selector in [('away', 'td.awayteam'), ('home', 'td.hometeam')]:
        cell = row.select_one(selector)
        label = cell.select_one('.team-name') if cell else None
        if label is None or not label.get_text(' ', strip=True):
            raise SourceError(f'Presto fixture has no {side} program.')
        name = label.get_text(' ', strip=True)
        if normalize_name(name) in {'tba', 'tbd', 'winner', 'loser'}:
            raise SourceError('Presto fixture has an unresolved participant.')
        output[side + '_team_name'] = name
        score = cell.select_one('.result')
        value = score.get_text(' ', strip=True) if score else ''
        if value and not re.fullmatch(r'\d+', value):
            raise SourceError('Malformed published Presto score.')
        if status == 'FINAL' and not value:
            raise SourceError('Final Presto fixture is missing a published score.')
        output[side + '_score'] = int(value) if value else None
        image = cell.select_one('img[src]')
        output[side + '_source'] = {'aliases': [], 'athletics_url': '',
                                  'logo_url': urljoin(source_url, image['src']) if image else ''}
    if normalize_name(output['away_team_name']) == normalize_name(output['home_team_name']):
        raise SourceError('Presto fixture has identical participants.')
    if (output['away_score'] is None) != (output['home_score'] is None):
        raise SourceError('Presto fixture publishes only one score.')
    for link in row.select('td.links a[href]'):
        description = link.get('aria-label', '')
        if 'box score' in (link.get_text(' ', strip=True) + ' ' + description).lower():
            candidate = canonical_url(urljoin(source_url, link['href']))
            if output['box_score_url'] and output['box_score_url'] != candidate:
                # Prefer the school's native HTML box score over a conference XML mirror.
                if not re.search(r'\.xml(?:\?|$)', candidate, re.I):
                    output['box_score_url'] = candidate
            else:
                output['box_score_url'] = candidate
        clock = re.search(r'\b(?:' + '|'.join(MONTHS) + r')\s+\d{1,2}\s+(\d{1,2}:\d\d\s*[AP]M)\b', description, re.I)
        if clock:
            output['game_time'] = clock[1]
    return output


def parse_presto_calendar(content, *, conference_slug, source_url, sport, start, end, errors=None):
    if sport not in {'baseball', 'softball'} or start.year != end.year or start > end:
        raise SourceError('Presto calendar needs one explicit season and valid sport/date window.')
    soup = BeautifulSoup(content, 'html.parser')
    _heading(soup, season=start.year, sport=sport, kind='schedule')
    rows = soup.select('tr.event-row')
    if not rows:
        raise SourceError('No supported Presto calendar fixtures found.')
    games, quarantined = {}, set()
    for index, row in enumerate(rows):
        key = f'{conference_slug}:{sport}:presto:{row.get("data-event-id", "")}'
        try:
            game = _event(row, season=start.year, sport=sport, conference_slug=conference_slug, source_url=source_url)
            if key in quarantined:
                continue
            if key in games and games[key] != game:
                games.pop(key)
                quarantined.add(key)
                raise SourceError('Conflicting copies of one native Presto fixture.')
            games[key] = game
        except (SourceError, ValueError) as exc:
            games.pop(key, None)
            quarantined.add(key)
            if errors is None:
                raise SourceError(str(exc)) from exc
            errors.append({'source_id': row.get('data-event-id'), 'record_index': index,
                           'source_url': source_url, 'error': str(exc)})
    groups = Counter()
    source_order = {identity: index for index, identity in enumerate(games)}
    for game in sorted(games.values(), key=lambda item: (item['date'], _time_key(item['game_time']), source_order[item['source_event_id']])):
        group = (game['date'], *sorted([normalize_name(game['away_team_name']), normalize_name(game['home_team_name'])]))
        groups[group] += 1
        game['game_number'] = groups[group]
    # The source is a complete season page. Validate identities before slicing
    # dates, so a moved/conflicting copy cannot survive a daily refresh.
    return [game for game in games.values() if start <= game['date'] <= end]


def sunyac_members(content, *, season, sport):
    """2026 membership evidence is sport-specific; future seed lists are rejected."""
    from .catalog_sunyac import SUNYAC_CONFERENCES, SUNYAC_TEAM_ALIASES
    if season != 2026 or sport not in {'baseball', 'softball'}:
        raise SourceError('SUNYAC membership evidence is verified only for the requested 2026 season.')
    expected = SUNYAC_CONFERENCES['sunyac']['teams' if sport == 'baseball' else 'softball_teams']
    if sport == 'baseball':
        soup = BeautifulSoup(content, 'html.parser')
        _heading(soup, season=season, sport=sport, kind='standings')
        rows = soup.select('table tbody tr th.team-name a[href]')
        labels = [row.get_text(' ', strip=True) for row in rows]
    else:
        from pypdf import PdfReader
        if not content.startswith(b'%PDF'):
            raise SourceError('SUNYAC 2026 softball requires its reviewed official game-program PDF, not the contaminated conference standings.')
        text = '\n'.join(page.extract_text() for page in PdfReader(io.BytesIO(content)).pages)
        if '2026 Cortland Softball Scoreboard' not in text or 'SUNYAC STANDINGS' not in text:
            raise SourceError('The official program does not identify 2026 softball standings.')
        section = text.split('SUNYAC STANDINGS', 1)[1].split('top 6 qualify', 1)[0]
        labels = re.findall(r'^\s*([A-Za-z][A-Za-z .-]+?)\s+\d+-\d+\s+\d+-\d+\s*$', section, re.M)
    matched = []
    for name, abbreviation, host in expected:
        aliases = {normalize_name(value) for value in [name, *SUNYAC_TEAM_ALIASES[abbreviation]]}
        found = [label for label in labels if normalize_name(label) in aliases]
        if len(found) != 1:
            raise SourceError(f'Official SUNYAC {sport} membership does not uniquely establish {name}.')
        matched.append({'label': found[0], 'schedule_url': f'https://{host}/sports/{sport}/schedule/{season}', 'logo_url': ''})
    if len(labels) != len(expected):
        raise SourceError('SUNYAC membership includes unverified extra programs.')
    return matched


def sunyac_standings_for_season(*, season, sport, capture_dir=None, refresh=False):
    from .catalog_sunyac import SUNYAC_PROGRAM_URL, SUNYAC_SOFTBALL_SCHEDULE
    if season != 2026:
        raise SourceError('No reviewed SUNYAC membership evidence for this season.')
    url = SUNYAC_PROGRAM_URL if sport == 'softball' else 'https://sunyacsports.com/sports/bsb/2025-26/standings'
    content = fetch_source(url, capture_dir=capture_dir, refresh=refresh)
    members = sunyac_members(content, season=season, sport=sport)
    if sport == 'softball':
        # Independent native schedule explicitly labels all nine conference opponents.
        schedule = fetch_source(SUNYAC_SOFTBALL_SCHEDULE, capture_dir=capture_dir, refresh=refresh)
        soup = BeautifulSoup(schedule, 'html.parser')
        _heading(soup, season=season, sport=sport, kind='schedule')
        opponents = set()
        for row in soup.select('.sidearm-schedule-game'):
            marker = row.select_one('.sidearm-schedule-game-conference-conference')
            name = row.select_one('.sidearm-schedule-game-opponent-name')
            if marker and name and 'SUNYAC' in marker.get_text():
                label = re.sub(r'\s*\(Game \d+\)\s*$', '', name.get_text(' ', strip=True), flags=re.I)
                opponents.add(normalize_name(label))
        expected = {normalize_name(row['label']) for row in members if normalize_name(row['label']) != 'cortland'}
        # The native school uses “Buffalo St.” where the program prints “Buffalo State”.
        opponents = {'buffalostate' if name == 'buffalost' else name for name in opponents}
        if opponents != expected:
            raise SourceError('Official SUNYAC softball program and conference-marked school schedule disagree.')
    return url, members
