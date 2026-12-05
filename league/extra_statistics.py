"""Optional published game statistics, independent of fantasy scoring.

An absent column or note is unknown. A complete published column or named
statistic note can establish zero. No plate-appearance total is guessed from
components that may omit interference or other source events.
"""
import re


HITTING_EXTRA_COLUMNS = {
    'sac_flies': 'SF', 'sac_bunts': 'SH', 'strikeouts_looking': 'KL',
    'grounded_into_double_plays': 'GDP', 'putouts': 'PO', 'assists': 'A',
    'errors': 'E', 'plate_appearances': 'PA',
}
PITCHING_EXTRA_COLUMNS = {
    'batters_faced': 'BF', 'hit_batters': 'HBP', 'intentional_walks': 'IBB',
    'wild_pitches': 'WP', 'balks': 'BK', 'groundouts': 'GO', 'flyouts': 'FO',
    'pitches': 'NP', 'strikes': 'STRIKES',
}
HITTING_EXTRA_FIELDS = tuple(HITTING_EXTRA_COLUMNS)
PITCHING_EXTRA_FIELDS = tuple(PITCHING_EXTRA_COLUMNS)


def validate_optional_statistics(raw, *, pitching=False):
    """Return supplied optional fields; reject malformed published integers."""
    fields = PITCHING_EXTRA_FIELDS if pitching else HITTING_EXTRA_FIELDS
    result = {}
    for field in fields:
        if field not in raw:
            continue
        value = raw[field]
        if value is not None and (type(value) is not int or not 0 <= value <= 100000):
            raise ValueError(f'{field} must be null or a nonnegative integer up to 100000.')
        result[field] = value
    if pitching:
        bf, hbp, ibb = (result.get(key) for key in ('batters_faced', 'hit_batters', 'intentional_walks'))
        if ibb is not None and ibb > raw.get('bb', 100000):
            raise ValueError('Intentional walks exceed walks.')
        if bf is not None and bf < max(raw.get('so', 0), raw.get('hits', 0) + raw.get('bb', 0) + (hbp or 0)):
            raise ValueError('Batters faced is smaller than the published batting outcomes.')
        pitches, strikes = result.get('pitches'), result.get('strikes')
        if pitches is not None and strikes is not None and strikes > pitches:
            raise ValueError('Strikes exceed pitches.')
    else:
        looking = result.get('strikeouts_looking')
        if looking is not None and looking > raw.get('so', 100000):
            raise ValueError('Strikeouts looking exceed strikeouts.')
        gdp = result.get('grounded_into_double_plays')
        if gdp is not None and gdp > raw.get('ab', 100000):
            raise ValueError('Double-play groundouts exceed at-bats.')
        pa = result.get('plate_appearances')
        if pa is not None:
            minimum = sum(raw.get(key, 0) for key in ('ab', 'bb', 'hbp'))
            minimum += (result.get('sac_flies') or 0) + (result.get('sac_bunts') or 0)
            if pa < minimum:
                raise ValueError('Plate appearances are smaller than the published batting outcomes.')
    return result


def merge_extra_statistics(soup, output, teams):
    """Merge game-only rich tables/notes by the already validated player names.

    Composite basic columns must agree with the original line, every rich-table
    player must resolve, and optional totals are checked where published.
    Partial pitch tracking is reported and left unknown, preserving core logs.
    """
    from .sources import (HITTING_COLUMNS, PITCHING_COLUMNS, SourceError, _number,
                          _player_name, _team_label, match_name, parse_outs)
    warnings = []
    quarantined_tracking_teams = set()

    def assign(record, field, value):
        if field == 'pitches' and record.get(field) == 0 and value and (record['outs'] or record.get('batters_faced')):
            # Native exports use zero NP placeholders beside an explicit,
            # complete pitches-strikes note for the same pitcher.
            record[field] = None
        if field in record and record[field] is not None and value is not None and record[field] != value:
            raise SourceError(f'Conflicting optional {field} for {record["first_name"]} {record["last_name"]}.')
        if value is not None or field not in record:
            record[field] = value

    def integer(value, label):
        value = ' '.join(value.split())
        return None if value in ('', '-', '--', '—') else _number(value, label)

    def table_team(table):
        heading = table.caption or table.find_previous(['h1', 'h2', 'h3', 'h4', 'h5'])
        if heading is None:
            raise SourceError('Optional statistics lack their source team.')
        label = re.sub(r'\b(?:composite|team)\b', '', heading.get_text(' ', strip=True), flags=re.I)
        return _team_label(label, teams)

    def apply_note(records, key, value, *, presto=False):
        if presto:
            from .presto_boxscore import _people
            counts = _people(value, records) if value.strip().lower() not in ('none', '-') else {}
        else:
            counts = {}
            if value.strip().lower() not in ('none', '-'):
                for fragment in re.split(r'\s*;\s*', value):
                    match = re.fullmatch(r'(.+?)(?:\s*\((\d+)\))?', fragment.strip())
                    if not match:
                        raise SourceError(f'Cannot parse optional {key} note.')
                    first, last = _player_name(match[1])
                    player = match_name(first, last, records)
                    if player is None:
                        raise SourceError(f'Optional {key} note identifies an unknown player.')
                    index = next(i for i, item in enumerate(records) if item is player)
                    if index in counts:
                        raise SourceError(f'Optional {key} note repeats a player.')
                    counts[index] = int(match[2] or 1)
        for index, record in enumerate(records):
            assign(record, key, counts.get(index, 0))

    native = bool(soup.select('.game-boxscore.bsb, .game-boxscore.sball'))
    for table in soup.select('table'):
        caption = table.caption.get_text(' ', strip=True) if table.caption else ''
        if re.search(r'\b(?:season|cumulative)\b', caption, re.I):
            continue
        headers = [cell.get_text(' ', strip=True).upper() for cell in table.select('thead tr:last-child th')]
        kind = ('hitting' if {'AB', 'R', 'H', 'RBI', 'BB', 'SO'} <= set(headers) else
                'pitching' if {'IP', 'H', 'R', 'ER', 'BB', 'SO'} <= set(headers) else None)
        if kind is None:
            continue
        columns = HITTING_EXTRA_COLUMNS if kind == 'hitting' else PITCHING_EXTRA_COLUMNS
        core = HITTING_COLUMNS if kind == 'hitting' else PITCHING_COLUMNS
        extras = {field: column for field, column in columns.items() if column in headers}
        # Native notes are attached to the exact player table by its container.
        notes = table.find_next_sibling('dl')
        box = table.find_parent(class_='stats-box') if native else None
        if not extras and notes is None and box is None:
            continue
        team = table_team(table)
        records = output[kind][team]
        index = {column: number for number, column in enumerate(headers)}
        name_index = next((index[name] for name in ('PLAYER', 'NAME', 'BATTERS', 'PITCHERS', 'HITTERS') if name in index), 0)
        if len(headers) != len(index):
            raise SourceError('Optional stat table contains repeated column headers.')
        if re.search(r'\bcomposite\b', caption, re.I):
            # Some official publishers swap the two composite captions. The
            # already validated basic tables remain authoritative. Quarantine
            # that optional table; never reassign it to an opponent by names
            # or matching statistics, and never invent its optional zeroes.
            identities = []
            for row in table.select('tbody tr'):
                cells = row.find_all(['td', 'th'], recursive=False)
                if len(cells) != len(headers):
                    continue
                if re.fullmatch(r'Totals?:?', cells[name_index].get_text(' ', strip=True), re.I):
                    continue
                first, last = _player_name(cells[name_index])
                try:
                    record = match_name(first, last, records)
                except SourceError:
                    record = None
                identities.append(id(record) if record is not None else None)
            if set(identities) != {id(record) for record in records} or len(identities) != len(records):
                warnings.append({'kind': kind, 'team': team, 'field': 'composite',
                    'reason': 'Optional composite table identities disagree with its labeled basic team table; table not imported.'})
                continue
        found, totals = set(), None
        for row in table.select('tbody tr, tfoot tr'):
            cells = row.find_all(['td', 'th'], recursive=False)
            # Existing core parsing handles the reviewed malformed blank-IP
            # totals wrapper; optional fields in that wrapper stay unknown.
            if len(cells) != len(headers):
                if row.get_text(' ', strip=True) and not re.match(r'^Totals?\b', row.get_text(' ', strip=True), re.I):
                    raise SourceError('Optional stat row does not align with its headers.')
                continue
            name = cells[name_index].get_text(' ', strip=True)
            if re.fullmatch(r'Totals?:?', name, re.I):
                totals = {field: integer(cells[index[column]].get_text(' ', strip=True), column) for field, column in extras.items()}
                continue
            first, last = _player_name(cells[name_index])
            record = match_name(first, last, records)
            if record is None:
                raise SourceError(f'Rich {kind} table has an unknown player: {first} {last}.')
            identity = id(record)
            if identity in found:
                raise SourceError('Rich stat table repeats a player.')
            found.add(identity)
            for field, column in core.items():
                if column not in index:
                    continue
                raw = cells[index[column]].get_text(' ', strip=True)
                actual = parse_outs(raw) if field == 'outs' else _number(raw, column)
                if actual != record[field]:
                    raise SourceError(f'Composite {kind} {field} disagrees with the original player line.')
            for field, column in extras.items():
                assign(record, field, integer(cells[index[column]].get_text(' ', strip=True), column))
        if found and found != {id(record) for record in records}:
            raise SourceError('Rich stat table omits a player from the original game table.')
        if totals:
            for field, total in totals.items():
                if total is not None and all(record.get(field) is not None for record in records) and sum(record[field] for record in records) != total:
                    if field in ('pitches', 'strikes'):
                        warnings.append({'kind': kind, 'team': team, 'field': field, 'published_total': total,
                                         'reason': 'Published pitch tracking total is incomplete.'})
                        for record in records:
                            record['pitches'] = record['strikes'] = None
                        if total > 0:
                            quarantined_tracking_teams.add(team)
                    else:
                        raise SourceError(f'Optional {kind} {field} rows disagree with their source total.')
        note_fields = ({'SF': 'sac_flies', 'SAC FLY': 'sac_flies', 'SH': 'sac_bunts', 'SAC': 'sac_bunts', 'E': 'errors'}
                       if kind == 'hitting' else {'HBP': 'hit_batters', 'IBB': 'intentional_walks', 'WP': 'wild_pitches', 'BK': 'balks'})
        if notes is not None and not native:
            for label in notes.select('dt'):
                field = note_fields.get(label.get_text(' ', strip=True).rstrip(':').upper())
                if field:
                    value = label.find_next_sibling('dd')
                    if value is None:
                        raise SourceError('Optional statistic note has no player list.')
                    apply_note(records, field, value.get_text(' ', strip=True))
        if box is not None:
            for summary in box.select('.stats-summary'):
                for label in summary.select('strong'):
                    key = label.get_text(' ', strip=True).rstrip(':').upper()
                    if kind == 'pitching' and key == 'PITCHES-STRIKES':
                        from .presto_boxscore import _known_player
                        text = label.parent.get_text(' ', strip=True).split(':', 1)[-1].strip()
                        pieces = list(re.finditer(r'([^()]+)\((\d+)\s*-\s*(\d+)\)', text))
                        if not pieces or re.sub(r'[^()]+\(\d+\s*-\s*\d+\)', '', text).strip(' ,;'):
                            raise SourceError('Native pitches-strikes note is malformed.')
                        mentioned = set()
                        for piece in pieces:
                            record = _known_player(piece[1].strip(' ,;'), records)
                            if record is None or id(record) in mentioned:
                                raise SourceError('Native pitches-strikes note has no unique pitcher identity.')
                            mentioned.add(id(record))
                            assign(record, 'pitches', int(piece[2]))
                            assign(record, 'strikes', int(piece[3]))
                        continue
                    field = note_fields.get(key)
                    if field:
                        value = label.find_next_sibling('span')
                        if value is None:
                            raise SourceError('Optional native statistic note has no player list.')
                        apply_note(records, field, value.get_text(' ', strip=True), presto=True)
    for kind in ('hitting', 'pitching'):
        for team, records in output[kind].items():
            for record in records:
                if kind == 'pitching' and team in quarantined_tracking_teams:
                    record['pitches'] = record['strikes'] = None
                if kind == 'pitching' and record.get('pitches') is not None:
                    pitches = record['pitches']
                    if pitches < 3 * record['so'] or (pitches == 0 and (record['outs'] or record.get('batters_faced'))):
                        warnings.append({'kind': kind, 'team': team, 'first_name': record['first_name'],
                                         'last_name': record['last_name'], 'field': 'pitches', 'published': pitches,
                                         'reason': 'Published pitch tracking is incomplete for this appearance.'})
                        record['pitches'] = record['strikes'] = None
                try:
                    validate_optional_statistics(record, pitching=kind == 'pitching')
                except ValueError as exc:
                    raise SourceError(str(exc)) from exc
    if warnings:
        output['extra_stat_warnings'] = warnings
    return output
