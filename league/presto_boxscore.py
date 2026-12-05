"""Strict native Presto game context and DOM normalization for shared stat validation."""
import datetime as dt
from functools import lru_cache
import re
from urllib.parse import urljoin, urlsplit


def _text(node):
    return ' '.join(node.get_text(' ', strip=True).split())


def _known_player(value, players):
    from .sources import SourceError, _player_name, match_name, normalize_name
    first, last = _player_name(value)
    player = match_name(first, last, players)
    if player is not None:
        return player
    # Some complete play feeds publish surnames only. This attributes an event
    # to a uniquely named athlete already present in this game's full table;
    # it never creates a roster identity from a surname.
    matches = [row for row in players if normalize_name(value) == normalize_name(row['last_name'])]
    if not matches:
        target = {'first_name': first, 'last_name': last}
        matches = [row for row in players if match_name(row['first_name'], row['last_name'], [target]) is not None]
    if len(matches) > 1:
        raise SourceError('Native Presto note or play identifies multiple athletes in this table.')
    return matches[0] if matches else None


def _people(value, players):
    """Resolve a complete comma-separated source list against this table only.

    Names may themselves contain a comma or suffix. Consider only complete
    partitions with uniquely matched names; never choose by prefix or order.
    """
    from .sources import SourceError
    value = ' '.join(value.split())
    if not value or len(value) > 10_000:
        raise SourceError('Native Presto stat note has an empty or oversized player list.')
    boundaries = [match.start() for match in re.finditer(r'[,;]', value)] + [len(value)]
    if len(boundaries) > 2 * len(players) + 4:
        raise SourceError('Native Presto stat note has too many fragments for this player table.')

    @lru_cache(maxsize=None)
    def parse(start):
        solutions = []
        for end in boundaries:
            if end < start:
                continue
            fragment = value[start:end].strip()
            match = re.fullmatch(r'(.+?)(?:\s*\((\d+)\))?', fragment)
            if not match:
                continue
            try:
                player = _known_player(match[1], players)
            except SourceError:
                continue
            if player is None:
                continue
            count = int(match[2] or 1)
            if count < 1:
                raise SourceError('Native Presto stat note has a nonpositive count.')
            index = next(i for i, row in enumerate(players) if row is player)
            tails = [()] if end == len(value) else parse(end + 1)
            for tail in tails:
                solution = ((index, count), *tail)
                if solution not in solutions:
                    solutions.append(solution)
                if len(solutions) > 1:
                    return tuple(solutions)
        return tuple(solutions)

    solutions = parse(0)
    if len(solutions) != 1 or len({index for index, count in solutions[0]}) != len(solutions[0]):
        raise SourceError(f'Native Presto stat note has no unique complete player list: {value!r}.')
    return {index: count for index, count in solutions[0]}


def prepare_native_boxscore(soup, *, teams, game_date=None, sport=None):
    """Return native context or None; validate context before changing any markup."""
    from .sources import SourceError, _number, _player_name, _team_label, canonical_url
    native = soup.select('.game-boxscore.bsb, .game-boxscore.sball')
    if not native:
        return None
    if len(native) != 1:
        raise SourceError('Native Presto box score has conflicting game containers.')
    container = native[0]
    if soup.html is None or soup.head is None or soup.body is None or container.find_parent('body') is not soup.body:
        raise SourceError('Native Presto context requires a complete HTML document.')
    codes = set(container.get('class', [])) & {'bsb', 'sball'}
    if len(codes) != 1:
        raise SourceError('Native Presto box score has conflicting sport classes.')
    canonicals = soup.select('link[rel="canonical"][href]')
    if len(canonicals) != 1 or canonicals[0].find_parent('head') is not soup.head:
        raise SourceError('Native Presto box score needs one canonical game URL.')
    canonical = canonical_url(canonicals[0]['href'])
    path = urlsplit(canonical).path
    route = re.fullmatch(r'/sports/(bsb|sball)/((?:19|20|21)\d{2})-(\d{2})/boxscores/(\d{8})_[A-Za-z0-9_-]+\.(?:xml|html)', path)
    if route is None:
        raise SourceError('Native Presto canonical URL does not identify this game and sport.')
    # Presto uses the bsb CSS template for both diamond sports. The actual
    # sport is pinned by the canonical game route, social URLs, active game
    # link and team/player statistics links, rather than that styling class.
    code = route[1]
    source_sport = {'bsb': 'baseball', 'sball': 'softball'}[code]
    if sport is not None and sport != source_sport:
        raise SourceError('Native Presto box score sport differs from the requested sport.')
    primary_headings = ([soup.title] if soup.title else []) + container.select('h1')
    for heading in primary_headings:
        text = _text(heading)
        stated_sports = set(value.lower() for value in re.findall(r'\b(baseball|softball)\b', text, re.I))
        if stated_sports and stated_sports != {source_sport}:
            raise SourceError('Native Presto primary heading contradicts its game sport.')
        if re.search(r'\bbox\s*score\b', text, re.I):
            for year in re.finditer(r'\b((?:19|20|21)\d{2})(?:\s*[-/]\s*(\d{4}|\d{2}))?\b', text):
                starting = int(year[1])
                ending = starting
                if year[2]:
                    ending = int(year[2]) if len(year[2]) == 4 else starting // 100 * 100 + int(year[2])
                    if ending != starting + 1:
                        raise SourceError('Native Presto primary heading has an inconsistent academic season.')
                if ending != int(route[2]) + 1:
                    raise SourceError('Native Presto primary heading contradicts its game season.')
    active = container.select('#boxscore-tab[href]')
    if len(active) != 1 or canonical_url(urljoin(canonical, active[0]['href'])) != canonical:
        raise SourceError('Native Presto active box-score link disagrees with its canonical identity.')
    season = int(route[2]) + 1
    if season % 100 != int(route[3]):
        raise SourceError('Native Presto academic season is inconsistent.')
    try:
        source_date = dt.datetime.strptime(route[4], '%Y%m%d').date()
    except ValueError as exc:
        raise SourceError('Native Presto canonical game date is invalid.') from exc
    if source_date.year != season or (game_date is not None and source_date != game_date):
        raise SourceError('Native Presto game date or season differs from the requested game.')
    social = [node['content'] for node in soup.select('meta[name="twitter:url"][content], meta[property="og:url"][content]')]
    if not social or any(canonical_url(url) != canonical for url in social):
        raise SourceError('Native Presto canonical and social game identities disagree.')
    h1_dates = []
    heading_participants = []
    visible_orders = []
    for heading in container.select('h1'):
        match = re.match(r'^([A-Za-z]+ \d{1,2}, \d{4})\s+', _text(heading))
        if match:
            try:
                h1_dates.append(dt.datetime.strptime(match[1], '%B %d, %Y').date())
            except ValueError as exc:
                raise SourceError('Native Presto visible game date is invalid.') from exc
            matchup = re.fullmatch(r'(.+?)\s+(?:at|vs\.?)\s+(.+)', _text(heading)[match.end():], re.I)
            if matchup is None:
                raise SourceError('Native Presto visible matchup has no two named opponents.')
            ordered = (_team_label(matchup[1], teams), _team_label(matchup[2], teams))
            heading_participants.append(set(ordered))
            visible_orders.append(ordered)
    social_dates = []
    for node in soup.select('meta[property="og:title"][content]'):
        match = re.search(r'\bBox Score\s*-\s*(\d{1,2}/\d{1,2}/\d{4})\s*$', node['content'], re.I)
        if match:
            try:
                social_dates.append(dt.datetime.strptime(match[1], '%m/%d/%Y').date())
            except ValueError as exc:
                raise SourceError('Native Presto social game date is invalid.') from exc
            matchup = re.fullmatch(r'(.+?)\s+(?:at|vs\.?)\s+(.+?)\s*-\s*$', node['content'][:match.start()], re.I)
            if matchup is None:
                raise SourceError('Native Presto social matchup has no two named opponents.')
            heading_participants.append({_team_label(matchup[1], teams), _team_label(matchup[2], teams)})
    if not h1_dates or not social_dates or set(h1_dates + social_dates) != {source_date}:
        raise SourceError('Native Presto visible, social and canonical game dates disagree.')
    if any(participants != set(teams) for participants in heading_participants):
        raise SourceError('Native Presto heading participants differ from the requested opponents.')
    line_tables = [table for table in container.select('table') if table.caption and _text(table.caption).lower() == 'line score']
    if len(line_tables) != 1 or len(teams) != 2:
        raise SourceError('Native Presto game requires two opponents and one independent line score.')
    line_table = line_tables[0]
    headers = [_text(node).upper() for node in line_table.select('thead tr:last-child th')]
    if not headers or headers[0] != 'FINAL' or not {'R', 'H'} <= set(headers):
        raise SourceError('Native Presto line score is not a completed game.')
    lines = {}
    inning_columns = [(index, int(value)) for index, value in enumerate(headers) if value.isdigit()]
    if [number for index, number in inning_columns] != list(range(1, len(inning_columns) + 1)) or not inning_columns:
        raise SourceError('Native Presto line score innings are missing or unordered.')
    played_halves = set()
    for row in line_table.select('tbody tr'):
        cells = row.find_all(['th', 'td'], recursive=False)
        if len(cells) != len(headers):
            raise SourceError('Native Presto line score cells do not align.')
        team = _team_label(_text(cells[0]), teams)
        if team in lines:
            raise SourceError('Native Presto line score repeats one opponent.')
        lines[team] = {field: _number(_text(cells[headers.index(column)]), 'Presto line score ' + column)
                       for field, column in [('runs', 'R'), ('hits', 'H')]}
        for index, inning in inning_columns:
            value = _text(cells[index])
            if value.upper() != 'X':
                _number(value, 'Native Presto inning runs')
                played_halves.add((team, inning))
    if set(lines) != set(teams):
        raise SourceError('Native Presto line score participants differ from the requested opponents.')
    if any(order != tuple(lines) for order in visible_orders):
        raise SourceError('Native Presto visible home/away order disagrees with its line score.')
    tables, people = {}, {}
    linked_athletes = 0
    for table in container.select('table'):
        headers = [_text(node).upper() for node in table.select('thead tr:last-child th')]
        kind = 'hitting' if {'AB', 'R', 'H', 'RBI', 'BB', 'SO'} <= set(headers) else 'pitching' if {'IP', 'H', 'R', 'ER', 'BB', 'SO'} <= set(headers) else None
        if kind is None:
            continue
        if table.caption is None:
            raise SourceError('Native Presto statistics have no opponent caption.')
        label = re.fullmatch(r'(.+?)\s+(Batters|Pitchers)', _text(table.caption), re.I)
        if label is None or (label[2].lower() == 'batters') != (kind == 'hitting'):
            raise SourceError('Native Presto caption disagrees with its stat table.')
        team = _team_label(label[1], teams)
        if (kind, team) in tables:
            raise SourceError('Native Presto repeats a team statistics table.')
        rows = []
        player_links = table.select('a.player-name[href]')
        expected_prefix = f'/sports/{code}/{route[2]}-{route[3]}/players/'
        if any(not urlsplit(urljoin(canonical, anchor['href'])).path.startswith(expected_prefix)
               for anchor in player_links):
            raise SourceError('Native Presto athlete links disagree with the game sport or academic season.')
        linked_athletes += len(player_links)
        for row in table.select('tbody tr, tfoot tr'):
            cells = row.find_all(['th', 'td'], recursive=False)
            if len(cells) != len(headers):
                raise SourceError('Native Presto player statistics do not align with headers.')
            if re.fullmatch(r'Totals?:?', _text(cells[0]), re.I):
                continue
            for position in cells[0].select('span.position'):
                if not re.fullmatch(r'(?:p|c|1b|2b|3b|ss|lf|cf|rf|of|dh|dp|flex|ph|pr)(?:/(?:p|c|1b|2b|3b|ss|lf|cf|rf|of|dh|dp|flex|ph|pr))*', _text(position), re.I):
                    raise SourceError('Native Presto name decoration is not a recognized lineup position.')
                position.decompose()
            first, last = _player_name(cells[0])
            if not first or not last:
                raise SourceError('Native Presto has an anonymous or incomplete athlete identity.')
            rows.append({'first_name': first, 'last_name': last})
        tables[kind, team], people[kind, team] = table, rows
    if set(tables) != {(kind, team) for kind in ('hitting', 'pitching') for team in teams}:
        raise SourceError('Native Presto must publish both complete stat tables for each opponent.')
    if not linked_athletes:
        raise SourceError('Native Presto has no athlete links identifying its game sport and season.')
    # Resolve the explicit plate appearances before replacing captions. Pitcher
    # HBP notes independently constrain this field when batting tables omit it.
    hbp = {team: {} for team in teams}
    seen = {}
    for table in container.select('table'):
        headings = table.select('h3')
        if not headings:
            continue
        if len(headings) != 1:
            raise SourceError('Native Presto inning table has conflicting headings.')
        label = re.fullmatch(r'(.+?)\s+(Top|Bottom) of (\d+)(?:st|nd|rd|th) Inning', _text(headings[0]), re.I)
        if label is None:
            continue
        offense = _team_label(label[1], teams)
        descriptions = [_text(cell) for cell in table.select('td.text')]
        key = (offense, label[2].lower(), int(label[3]))
        expected_half = 'top' if offense == next(iter(lines)) else 'bottom'
        if key[1] != expected_half:
            raise SourceError('Native Presto play-by-play assigns an inning to the wrong opponent.')
        if (offense, key[2]) not in played_halves:
            if descriptions:
                raise SourceError('Native Presto has plays in an unplayed line-score inning.')
            continue
        if not descriptions:
            raise SourceError('Native Presto has no complete play-by-play for a played inning.')
        if key in seen:
            if seen[key] != descriptions:
                raise SourceError('Native Presto responsive play-by-play copies disagree.')
            continue
        seen[key] = descriptions
        for description in descriptions:
            hit = re.match(r'^(.+?)\s+hit by pitch\b', description, re.I)
            if not hit or re.search(r'\bno play\b', description, re.I):
                continue
            player = _known_player(hit[1], people['hitting', offense])
            if player is None:
                raise SourceError('Native Presto hit-by-pitch play has no unique batting identity.')
            index = next(i for i, item in enumerate(people['hitting', offense]) if item is player)
            hbp[offense][index] = hbp[offense].get(index, 0) + 1
        caption = soup.new_tag('caption')
        caption.string = f'{offense} - {label[2]} of {label[3]}'
        table.insert(0, caption)
    if {(team, inning) for team, half, inning in seen} != played_halves:
        raise SourceError('Native Presto lacks complete inning play-by-play needed to verify batting statistics.')
    expected_hbp = {}
    note_fields = {'2B': 'doubles', '3B': 'triples', 'HR': 'hr', 'SB': 'sb', 'CS': 'cs', 'HBP': 'hbp'}
    for (kind, team), table in tables.items():
        box = table.find_parent(class_='stats-box')
        if box is None:
            raise SourceError('Native Presto statistics lack their scoped summary container.')
        notes = {}
        for summary in box.select('.stats-summary'):
            for label in summary.select('strong'):
                key = _text(label).rstrip(':').upper()
                if key not in note_fields:
                    continue
                values = label.find_next_sibling('span')
                if values is None or key in notes:
                    raise SourceError('Native Presto statistic note is missing or repeated.')
                notes[key] = _people(_text(values), people[kind, team])
        if kind == 'pitching':
            expected_hbp[team] = sum(notes.get('HBP', {}).values())
        else:
            if 'HBP' in notes and notes['HBP'] != hbp[team]:
                raise SourceError('Native Presto batting HBP notes disagree with play-by-play.')
            notes['HBP'] = hbp[team]
            dl = soup.new_tag('dl')
            for key, values in notes.items():
                if not values:
                    continue
                label, value = soup.new_tag('dt'), soup.new_tag('dd')
                label.string = key
                value.string = '; '.join(f"{people[kind, team][index]['first_name']} {people[kind, team][index]['last_name']} ({count})"
                                        for index, count in values.items())
                dl.extend([label, value])
            table.insert_after(dl)
        table.caption.clear()
        table.caption.append(team)
    first, second = teams
    for offense, defense in [(first, second), (second, first)]:
        if sum(hbp[offense].values()) != expected_hbp[defense]:
            raise SourceError('Native Presto hit-by-pitch plays disagree with the opposing pitching notes.')
    return {'lines': lines, 'hbp': hbp, 'played_halves': played_halves}


def validate_native_totals(context, parsed):
    """Check the independent line score and opposing home runs after shared validation."""
    from .sources import SourceError
    for team, line in context['lines'].items():
        for field, total in line.items():
            if sum(row[field] for row in parsed['hitting'][team]) != total:
                raise SourceError(f'Native Presto {team} batting {field} disagrees with its line score.')
        for index, record in enumerate(parsed['hitting'][team]):
            if record['hbp'] != context['hbp'][team].get(index, 0):
                raise SourceError('Native Presto batting HBP values disagree with verified plate appearances.')
    first, second = context['lines']
    for offense, defense in [(first, second), (second, first)]:
        if sum(row['hr'] for row in parsed['hitting'][offense]) != sum(row['hr'] for row in parsed['pitching'][defense]):
            raise SourceError('Native Presto batting home runs disagree with opposing pitching totals.')
    away_innings = sum(team == first for team, inning in context['played_halves'])
    home_innings = sum(team == second for team, inning in context['played_halves'])
    if not home_innings <= away_innings <= home_innings + 1:
        raise SourceError('Native Presto line score has impossible played inning counts.')
    home_outs = sum(row['outs'] for row in parsed['pitching'][second])
    away_outs = sum(row['outs'] for row in parsed['pitching'][first])
    if home_outs != away_innings * 3:
        raise SourceError('Native Presto home pitching outs disagree with completed away innings.')
    home_walkoff = home_innings == away_innings and context['lines'][second]['runs'] > context['lines'][first]['runs']
    low, high = ((home_innings - 1) * 3, home_innings * 3) if home_walkoff else (home_innings * 3, home_innings * 3)
    if not low <= away_outs <= high:
        raise SourceError('Native Presto away pitching outs disagree with played home innings.')
    runs = {team: context['lines'][team]['runs'] for team in (first, second)}
    for team, opponent in [(first, second), (second, first)]:
        wins = sum(row['win'] for row in parsed['pitching'][team])
        losses = sum(row['loss'] for row in parsed['pitching'][team])
        saves = sum(row['save_game'] for row in parsed['pitching'][team])
        if wins != int(runs[team] > runs[opponent]) or losses != int(runs[team] < runs[opponent]) or saves > int(runs[team] > runs[opponent]):
            raise SourceError('Native Presto pitching decisions disagree with the final line score.')
