"""Read school fixtures without changing publisher identities or source records."""
from collections import defaultdict

from django.db.models import F, Q

from fantasy_baseball import clock
from league.game_identity import _signature
from league.models import RealGame, RealTeam, ScheduledGame
from league.sources import SourceError, canonical_url, normalize_name


def _url_key(url):
    try:
        return canonical_url(url) if url else ''
    except SourceError:
        return ''


def _team_resolver(teams):
    names, abbreviations, canonical, aliases = (defaultdict(set) for _ in range(4))
    indexed = {team.pk: team for team in teams}
    for team in indexed.values():
        names[team.name.casefold()].add(team.pk)
        abbreviations[team.abbreviation.casefold()].add(team.pk)
        for value in (team.name, team.abbreviation):
            canonical[normalize_name(value)].add(team.pk)
        for value in team.aliases:
            if isinstance(value, str):
                aliases[normalize_name(value)].add(team.pk)

    def resolve(name, *, sport):
        for mapping, key in ((names, name.casefold()), (abbreviations, name.casefold()),
                             (canonical, normalize_name(name)), (aliases, normalize_name(name))):
            found = mapping.get(key, set())
            if found:
                if len(found) == 1:
                    team = indexed[next(iter(found))]
                    if team.sport == sport:
                        return team
                break
        raise SourceError('No unique school identity for this published participant.')
    return resolve


def school_games(team, season, *, excluded_team_ids=None):
    """Keep published fixtures distinct unless current evidence proves a mirror."""
    from .catalog_scope import sample_program_ids
    excluded = sample_program_ids(season, team.sport) if excluded_team_ids is None else excluded_team_ids
    teams = RealTeam.objects.filter(sport=team.sport)
    resolve = _team_resolver(teams)
    imported = list(RealGame.objects.filter(Q(home_team=team) | Q(away_team=team), date__year=season,
        date__lte=clock.localdate(), home_team__sport=team.sport, away_team__sport=team.sport).exclude(
        Q(home_team_id__in=excluded) | Q(away_team_id__in=excluded) | Q(home_team_id=F('away_team_id'))).select_related('home_team', 'away_team'))
    by_url = defaultdict(list)
    for game in imported:
        if game.source_url:
            by_url[_url_key(game.source_url)].append(game)
    consumed = set()
    rows, mirrors, box_mirrors = [], {}, {}
    scheduled = ScheduledGame.objects.filter(sport=team.sport, date__year=season).exclude(
        conference__is_sample=True).exclude(status='REMOVED').filter(
        Q(conference__isnull=False) | ~Q(source_url='')).order_by('date', 'game_number', 'pk')
    for game in scheduled.iterator(chunk_size=500):
        details = game.source_details if isinstance(game.source_details, dict) else {}
        if details.get('identity_quarantine'):
            continue
        try:
            away = resolve(game.away_team_name, sport=game.sport)
        except SourceError:
            away = None
        try:
            home = resolve(game.home_team_name, sport=game.sport)
        except SourceError:
            home = None
        if not ((away and away.pk == team.pk) or (home and home.pk == team.pk)):
            continue
        if (away and away.pk in excluded) or (home and home.pk in excluded):
            continue
        if away and home and away.pk == home.pk:
            continue
        is_home = bool(home and home.pk == team.pk)
        opponent = away if is_home else home
        matching = [item for item in by_url.get(_url_key(game.box_score_url), [])
                    if game.box_score_url and item.date == game.date and item.game_number == game.game_number
                    and away and home and {item.away_team_id, item.home_team_id} == {away.pk, home.pk}]
        consumed.update(item.pk for item in matching)
        signature = _signature(game, resolve_team=resolve, away=away, home=home) if away and home else None
        own_score, opponent_score = (game.home_score, game.away_score) if is_home else (game.away_score, game.home_score)
        result = ''
        if game.status == 'FINAL' and own_score is not None and opponent_score is not None:
            result = 'W' if own_score > opponent_score else 'L' if own_score < opponent_score else 'T'
        row = {'date': game.date, 'game_number': game.game_number,
               'opponent': opponent.name if opponent else game.away_team_name if is_home else game.home_team_name,
               'opponent_team': opponent,
               'location': 'Neutral' if details.get('location_indicator') == 'N' else 'Home' if is_home else 'Away',
               'status': game.get_status_display(), 'game_time': game.game_time,
               'timezone': game.source_timezone, 'own_score': own_score, 'opponent_score': opponent_score,
               'result': result, 'box_score_url': game.box_score_url, 'imported': bool(matching)}
        row['imported_game'] = matching[0] if matching else None
        # Sparse historical rows may predate fixture-key metadata. An exact
        # box-score URL can still establish the same published fixture, but
        # conflicting status/scores and separate doubleheader ordinals remain.
        box_key = None
        box_url = _url_key(game.box_score_url)
        if box_url and away and home:
            box_key = (box_url, game.sport, game.date, game.game_number, game.status,
                       tuple(sorted(((away.pk, game.away_score), (home.pk, game.home_score)))))
        row['_evidence_rank'] = (bool(signature), bool(game.source_url), bool(game.start_time_utc),
                                 bool(game.conference_id), bool(game.game_time), bool(game.source_timezone))
        previous = box_mirrors.get(box_key) if box_key else None
        if previous is None and signature:
            previous = mirrors.get(signature)
        if previous is not None:
            imported_game = previous['imported_game'] or row['imported_game']
            imported_flag = previous['imported'] or row['imported']
            if row['_evidence_rank'] > previous['_evidence_rank']:
                previous.update(row)
            previous.update(imported=imported_flag, imported_game=imported_game)
            row = previous
        else:
            rows.append(row)
        if signature:
            mirrors[signature] = row
        if box_key:
            box_mirrors[box_key] = row
    missing = [game for game in imported if game.pk not in consumed]
    return rows, missing
