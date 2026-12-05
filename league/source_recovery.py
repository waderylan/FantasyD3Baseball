"""Recover alternate box scores from matching official school schedule rows.

Recovery never changes the conference fixture's opponents, date, score, or
doubleheader number. The caller must still validate the recovered box score.
"""
import datetime as dt
import re
from urllib.parse import urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from league.catalog_sources import CONFERENCES, conference_teams, school_aliases
from league.sources import SourceError, canonical_url, fetch_source, normalize_name, school_source_hosts, require_source_host


def _school_keys(values):
    keys = set()
    for value in values:
        keys.add(normalize_name(value))
        # Institutional nouns differ between the calendar and school schedule;
        # geographic qualifiers and Saint/State remain part of the identity.
        words = re.findall(r'[a-z0-9]+', str(value).lower())
        keys.add(''.join(word for word in words if word not in {'the', 'of', 'college', 'university'}))
    return keys - {''}


def _school_urls(game, side):
    metadata = game.get(side + '_source') or {}
    urls = []
    expected = _school_keys([game[side + '_team_name'], *metadata.get('aliases', [])])
    for slug in CONFERENCES:
        for name, abbreviation, domain in conference_teams(slug, game['sport']):
            if expected & _school_keys([name, *school_aliases(name, abbreviation)]):
                urls.append('https://' + domain)
    if metadata.get('athletics_url'):
        urls.append(metadata['athletics_url'])
    result = []
    for url in urls:
        try:
            parsed = urlsplit(canonical_url(url))
            schedule = urlunsplit((parsed.scheme, parsed.netloc,
                                   f'/sports/{game["sport"]}/schedule/{game["date"].year}', 'grid=true', ''))
        except (SourceError, ValueError):
            continue
        if schedule not in result:
            result.append(schedule)
        cards = urlsplit(schedule)._replace(query='').geturl()
        if cards not in result:
            result.append(cards)
    return result


def _schedule_time(value):
    text = value.strip().lower().replace('.', '').replace(' ', '')
    if text in {'noon', '12noon'}:
        return dt.time(12)
    for pattern in ('%I:%M%p', '%I%p'):
        try:
            return dt.datetime.strptime(text, pattern).time()
        except ValueError:
            pass
    return None


def _card_schedule_rows(soup, *, source_url, season, sport):
    """Read completed Sidearm cards from explicit dates, decisions and locations."""
    from league.opponent_discovery import opponent_label
    from league.presto_calendar import _heading
    _heading(soup, season=season, sport=sport, kind='schedule')
    records = {}
    for row in soup.select('li.sidearm-schedule-game'):
        result = row.select_one('.sidearm-schedule-game-result')
        result_text = result.get_text(' ', strip=True) if result else ''
        match = re.fullmatch(r'([WLT]),\s*(\d+)\s*-\s*(\d+)(?:\s*\([^)]*\)|\s*(?:[-,]\s*)?(?:F/)?\d+\s+inn(?:ings?)?\.?)?', result_text, re.I)
        if not match:
            if re.match(r'^[WLT]\s*,', result_text, re.I):
                raise SourceError('School schedule card has a malformed final score.')
            # An exhibition note, canceled game or unfinished score does not
            # establish a W/L/T final and cannot authorize a recovery.
            continue
        identity = row.get('data-game-id', '')
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', identity):
            raise SourceError('Completed school schedule card has no native game ID.')
        date_cell = row.select_one('.sidearm-schedule-game-opponent-date')
        spans = [span for span in date_cell.find_all('span', recursive=False) if not span.get('class')] if date_cell else []
        if not 1 <= len(spans) <= 2:
            raise SourceError('School schedule card has no unambiguous date and time fields.')
        date_text = spans[0].get_text(' ', strip=True)
        date_match = re.fullmatch(r'([A-Za-z]+)\.?\s+(\d{1,2})(?:,\s*(\d{4}))?(?:\s*\(([A-Za-z]{3})\.?\))?', date_text)
        if not date_match:
            raise SourceError(f'School schedule card has an unsupported date {date_text!r}.')
        month_name, day, explicit_year, weekday = date_match.groups()
        try:
            month = next(number for number in range(1, 13)
                         if month_name.lower() in {dt.date(2000, number, 1).strftime('%b').lower(),
                                                   dt.date(2000, number, 1).strftime('%B').lower()})
            date = dt.date(int(explicit_year or season), month, int(day))
        except (StopIteration, ValueError) as exc:
            raise SourceError('School schedule card has an invalid date.') from exc
        if date.year != season or (weekday and date.strftime('%a').lower() != weekday.lower()):
            raise SourceError('School schedule card date conflicts with the requested season or weekday.')
        locations = [side for side in ('home', 'away', 'neutral')
                     if 'sidearm-schedule-' + side + '-game' in row.get('class', [])]
        if len(locations) != 1:
            raise SourceError('School schedule card has an ambiguous game location.')
        name = row.select_one('.sidearm-schedule-game-opponent-name')
        opponent = opponent_label(name.get_text(' ', strip=True)) if name else ''
        if not opponent or normalize_name(opponent) in {'tba', 'tbd', 'opponent', 'bye'}:
            raise SourceError('Completed school schedule card has no verified opponent.')
        school_score, opponent_score = int(match[2]), int(match[3])
        if match[1].upper() != ('W' if school_score > opponent_score else 'L' if school_score < opponent_score else 'T'):
            raise SourceError('School schedule decision conflicts with its final score.')
        urls = list(dict.fromkeys(canonical_url(urljoin(source_url, link['href']))
                                 for link in row.select('.sidearm-schedule-game-links-boxscore a[href]')))
        if len(urls) > 1:
            raise SourceError('School schedule card lists conflicting box scores.')
        record = {'source_event_id': identity, 'date': date,
                  'time': spans[1].get_text(' ', strip=True) if len(spans) == 2 else '', 'at': locations[0],
                  'opponent': opponent, 'school_score': school_score, 'opponent_score': opponent_score,
                  'box_score_url': urls[0] if urls else ''}
        if identity in records and records[identity] != record:
            raise SourceError('Conflicting school schedule cards share one native game ID.')
        records[identity] = record
    return list(records.values())


def parse_school_schedule(content, *, source_url, season, sport):
    """Read explicit Sidearm grid fields or completed native schedule cards."""
    if sport not in {'baseball', 'softball'}:
        raise SourceError('Recovery sport must be baseball or softball.')
    soup = BeautifulSoup(content, 'html.parser')
    headings = ' '.join(tag.get_text(' ', strip=True) for tag in soup.select('title,h1,h2'))
    if not re.search(rf'\b{season}\b.*\b{sport}\b.*\bschedule\b', headings, re.I):
        raise SourceError(f'School source does not identify the {season} {sport} schedule.')
    records = []
    for table in soup.select('table'):
        headers = [cell.get_text(' ', strip=True).lower() for cell in table.select('thead tr:last-child th')]
        required = {'date', 'time', 'at', 'opponent', 'result', 'links'}
        if not required <= set(headers):
            continue
        if len(headers) != len(set(headers)):
            raise SourceError('School schedule contains duplicate grid headers.')
        index = {value: number for number, value in enumerate(headers)}
        for row in table.select('tr.sidearm-schedule-game'):
            cells = row.find_all(['td', 'th'], recursive=False)
            if len(cells) != len(headers):
                raise SourceError('School schedule row/header alignment changed.')
            result = cells[index['result']].get_text(' ', strip=True)
            match = re.fullmatch(r'([WLT]),\s*(\d+)\s*-\s*(\d+)(?:\s*\([^)]*\))?', result, re.I)
            if not match:
                # Canceled, postponed, upcoming, and unfinished rows have no
                # complete final score and cannot authorize recovery.
                continue
            date_text = cells[index['date']].get_text(' ', strip=True)
            date_match = re.fullmatch(r'([A-Za-z]+ \d{1,2}, \d{4})(?:\s*\([A-Za-z]+\))?', date_text)
            if not date_match:
                raise SourceError(f'School schedule has an unsupported date {date_text!r}.')
            try:
                date = dt.datetime.strptime(date_match.group(1), '%B %d, %Y').date()
            except ValueError as exc:
                raise SourceError(f'School schedule has an invalid date {date_text!r}.') from exc
            if date.year != season:
                raise SourceError('School schedule row is outside the requested season.')
            school_score, opponent_score = int(match.group(2)), int(match.group(3))
            decision = match.group(1).upper()
            if decision != ('W' if school_score > opponent_score else 'L' if school_score < opponent_score else 'T'):
                raise SourceError('School schedule decision conflicts with its final score.')
            links = cells[index['links']].select('.sidearm-schedule-game-links-boxscore a[href]')
            urls = list(dict.fromkeys(canonical_url(urljoin(source_url, link['href'])) for link in links))
            if len(urls) > 1:
                raise SourceError('School schedule row lists conflicting box scores.')
            records.append({'source_event_id': row.get('data-game-id', ''), 'date': date,
                            'time': cells[index['time']].get_text(' ', strip=True),
                            'at': cells[index['at']].get_text(' ', strip=True).lower(),
                            'opponent': cells[index['opponent']].get_text(' ', strip=True),
                            'school_score': school_score, 'opponent_score': opponent_score,
                            'box_score_url': urls[0] if urls else ''})
    if not records and soup.select_one('li.sidearm-schedule-game'):
        records = _card_schedule_rows(soup, source_url=source_url, season=season, sport=sport)
    if not records:
        raise SourceError('No completed school schedule rows found.')
    return records


def iter_boxscore_recoveries(game, *, capture_dir=None, refresh=False, maximum=2):
    """Yield at most two distinct school boxes authorized by exact schedule rows."""
    if type(maximum) is not int or not 1 <= maximum <= 2:
        raise SourceError('Recovery permits one or two official school alternatives.')
    if game.get('sport') not in {'baseball', 'softball'} or any(game.get(side + '_score') is None for side in ('away', 'home')):
        return
    scopes = {}
    for side in ('home', 'away'):
        urls = _school_urls(game, side)
        source_host = (game.get(side + '_source') or {}).get('athletics_url')
        allowed = school_source_hosts(source_host) if source_host else None
        if not source_host and urls:
            # A generic publisher alias can name two campuses. Neither the
            # other school's schedule nor a coincident score chooses one.
            groups = [school_source_hosts(url) for url in urls]
            allowed = set.intersection(*groups)
            if not allowed:
                return
        scopes[side] = (urls, allowed)
    failed_url = canonical_url(game['box_score_url']) if game.get('box_score_url') else ''
    seen, emitted = {failed_url}, 0
    for side, other_side in (('home', 'away'), ('away', 'home')):
        metadata = game.get(other_side + '_source') or {}
        opponent_keys = _school_keys([game[other_side + '_team_name'], *metadata.get('aliases', [])])
        urls, allowed = scopes[side]
        for schedule_url in urls:
            try:
                require_source_host(schedule_url, allowed)
                rows = parse_school_schedule(fetch_source(schedule_url, capture_dir=capture_dir, refresh=refresh,
                                             expected_hosts=school_source_hosts(schedule_url)), source_url=schedule_url,
                                             season=game['date'].year, sport=game['sport'])
            except SourceError:
                continue
            same_day = [row for row in rows if row['date'] == game['date'] and _school_keys([row['opponent']]) & opponent_keys]
            if len(same_day) > 1:
                times = [_schedule_time(row['time']) for row in same_day]
                if None in times or len(times) != len(set(times)):
                    # An ambiguous start time cannot establish a DH ordinal.
                    continue
                same_day.sort(key=lambda row: _schedule_time(row['time']))
            for number, row in enumerate(same_day, 1):
                if number != game['game_number']:
                    continue
                if row['at'] not in {side, 'neutral'}:
                    continue
                if (row['school_score'], row['opponent_score']) != (game[side + '_score'], game[other_side + '_score']):
                    continue
                url = row['box_score_url']
                if not url or url in seen:
                    continue
                expected_hosts = school_source_hosts(schedule_url)
                try:
                    require_source_host(url, expected_hosts)
                except SourceError:
                    continue
                seen.add(url)
                evidence = {'schedule_url': schedule_url, 'school': game[side + '_team_name'],
                            'date': row['date'].isoformat(), 'opponent': row['opponent'], 'game_number': number,
                            'school_score': row['school_score'], 'opponent_score': row['opponent_score']}
                yield {'box_score_url': url, 'provenance': [evidence], 'expected_hosts': sorted(expected_hosts)}
                emitted += 1
                if emitted >= maximum:
                    return


def recover_boxscore(game, *, capture_dir=None, refresh=False):
    """Return the first strictly verified school alternative, if available."""
    return next(iter_boxscore_recoveries(game, capture_dir=capture_dir, refresh=refresh, maximum=1), None)
