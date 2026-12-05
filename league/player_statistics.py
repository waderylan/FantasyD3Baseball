"""Shared player statistics from verified, season-scoped imported game lines.

This module never reads fantasy ownership, scoring weights or local corrections.
Optional fields remain unknown unless every contributing appearance supplies them.
"""
import datetime as dt
from collections import defaultdict
from decimal import Decimal

from django.db.models import Count, Exists, F, IntegerField, Max, Min, OuterRef, Q, Sum

from fantasy_baseball import clock
from .models import ConferenceMembership, HittingGameLog, PitchingGameLog, Player, RealTeam


HITTING_FIELDS = ('ab', 'runs', 'hits', 'doubles', 'triples', 'hr', 'rbi', 'bb', 'so', 'sb', 'cs', 'hbp')
PITCHING_FIELDS = ('outs', 'hits', 'runs', 'er', 'bb', 'so', 'hr', 'win', 'loss', 'save_game')
HITTING_OPTIONAL = ('sac_flies', 'sac_bunts', 'strikeouts_looking', 'grounded_into_double_plays',
                    'putouts', 'assists', 'errors', 'plate_appearances')
PITCHING_OPTIONAL = ('batters_faced', 'hit_batters', 'intentional_walks', 'wild_pitches', 'balks',
                     'groundouts', 'flyouts', 'pitches', 'strikes')
SPLITS = ('all', 'home', 'away', 'conference', 'nonconference')


def eligible_players(season, sport=''):
    """Verified annual membership is authoritative; sample programs stay private."""
    members = ConferenceMembership.objects.filter(season=season, team_id=OuterRef('real_team_id'),
        sport=F('team__sport'), conference__is_sample=False).exclude(team__conference__is_sample=True)
    players = Player.objects.filter(season=season).filter(Exists(members)).select_related('real_team')
    return players.filter(real_team__sport=sport) if sport else players


def _ratio(numerator, denominator):
    return Decimal(numerator) / Decimal(denominator) if numerator is not None and denominator is not None and denominator > 0 else None


def summarize(lines, kind, *, sport='baseball'):
    """Aggregate raw numerators before calculating rates, including rolling windows."""
    fields, optional = (HITTING_FIELDS, HITTING_OPTIONAL) if kind == 'hitting' else (PITCHING_FIELDS, PITCHING_OPTIONAL)
    totals = {'games': len(lines), **{key: sum(int(row.get(key, 0)) for row in lines) for key in fields}}
    totals['known_games'] = {key: sum(row.get(key) is not None for row in lines) for key in optional}
    for key in optional:
        totals[key] = sum(row[key] for row in lines) if lines and all(row.get(key) is not None for row in lines) else None
    dates = [row['date'] for row in lines if row.get('date')]
    totals['first_game'] = min(dates) if dates else None
    totals['last_game'] = max(dates) if dates else None
    if kind == 'hitting':
        totals['singles'] = totals['hits'] - totals['doubles'] - totals['triples'] - totals['hr']
        totals['total_bases'] = totals['hits'] + totals['doubles'] + 2 * totals['triples'] + 3 * totals['hr']
        totals['average'] = totals['avg'] = _ratio(totals['hits'], totals['ab'])
        totals['slugging'] = totals['slg'] = _ratio(totals['total_bases'], totals['ab'])
        totals['iso'] = _ratio(totals['doubles'] + 2 * totals['triples'] + 3 * totals['hr'], totals['ab'])
        sf = totals['sac_flies']
        totals['obp'] = _ratio(totals['hits'] + totals['bb'] + totals['hbp'],
            totals['ab'] + totals['bb'] + totals['hbp'] + sf) if sf is not None else None
        totals['ops'] = totals['obp'] + totals['slugging'] if totals['obp'] is not None and totals['slugging'] is not None else None
        totals['babip'] = _ratio(totals['hits'] - totals['hr'],
            totals['ab'] - totals['so'] - totals['hr'] + sf) if sf is not None else None
        totals['k_pct'] = _ratio(totals['so'] * 100, totals['plate_appearances'])
        totals['bb_pct'] = _ratio(totals['bb'] * 100, totals['plate_appearances'])
        fielding = (totals['putouts'], totals['assists'], totals['errors'])
        totals['fielding_pct'] = _ratio(fielding[0] + fielding[1], sum(fielding)) if None not in fielding else None
    else:
        period = 7 if sport == 'softball' else 9
        totals['ip'] = f"{totals['outs'] // 3}.{totals['outs'] % 3}"
        totals['era'] = _ratio(totals['er'] * period * 3, totals['outs'])
        totals['whip'] = _ratio((totals['hits'] + totals['bb']) * 3, totals['outs'])
        totals['k_bb'] = _ratio(totals['so'], totals['bb'])
        totals['k_per_game'] = _ratio(totals['so'] * period * 3, totals['outs'])
        totals['bb_per_game'] = _ratio(totals['bb'] * period * 3, totals['outs'])
        totals['k_pct'] = _ratio(totals['so'] * 100, totals['batters_faced'])
        totals['bb_pct'] = _ratio(totals['bb'] * 100, totals['batters_faced'])
        totals['k_bb_pct'] = _ratio((totals['so'] - totals['bb']) * 100, totals['batters_faced'])
        totals['strike_pct'] = _ratio(totals['strikes'] * 100, totals['pitches']) if totals['strikes'] is not None else None
        totals['pitches_per_inning'] = _ratio(totals['pitches'] * 3, totals['outs']) if totals['pitches'] is not None else None
    return totals


def totals_from_raw(raw, kind, *, sport='baseball'):
    """Apply the same formulas to a source-proven annual summary.

    Missing summary components stay unknown, including dependent rate statistics.
    Annual summaries never manufacture dated appearances for rolling charts.
    """
    fields = HITTING_FIELDS if kind == 'hitting' else PITCHING_FIELDS
    optional = HITTING_OPTIONAL if kind == 'hitting' else PITCHING_OPTIONAL
    values = {key: raw.get(key) for key in (*fields, *optional)}
    if any(value is not None and ((type(value) is not int and not (key in {'win', 'loss', 'save_game'} and type(value) is bool))
            or value < 0) for key, value in values.items()):
        raise ValueError('Annual statistic totals must be nonnegative whole numbers or unknown.')
    totals = summarize([{**{key: values[key] or 0 for key in fields}, **{key: values[key] for key in optional}}], kind, sport=sport)
    totals.update(values)
    totals['games'] = raw.get('games', raw.get('gp'))
    totals['games_started'] = raw.get('games_started', raw.get('gs'))
    totals['known_games'] = {key: totals['games'] if totals['games'] is not None and values[key] is not None else 0 for key in optional}
    if kind == 'hitting':
        dependencies = {'singles': ('hits', 'doubles', 'triples', 'hr'),
            'total_bases': ('hits', 'doubles', 'triples', 'hr'), 'average': ('hits', 'ab'), 'avg': ('hits', 'ab'),
            'slugging': ('hits', 'doubles', 'triples', 'hr', 'ab'), 'slg': ('hits', 'doubles', 'triples', 'hr', 'ab'),
            'iso': ('doubles', 'triples', 'hr', 'ab'), 'obp': ('hits', 'bb', 'hbp', 'ab', 'sac_flies'),
            'ops': ('hits', 'bb', 'hbp', 'ab', 'sac_flies', 'doubles', 'triples', 'hr'),
            'babip': ('hits', 'hr', 'ab', 'so', 'sac_flies'), 'k_pct': ('so', 'plate_appearances'),
            'bb_pct': ('bb', 'plate_appearances'), 'fielding_pct': ('putouts', 'assists', 'errors')}
    else:
        dependencies = {'ip': ('outs',), 'era': ('er', 'outs'), 'whip': ('hits', 'bb', 'outs'),
            'k_bb': ('so', 'bb'), 'k_per_game': ('so', 'outs'), 'bb_per_game': ('bb', 'outs'),
            'k_pct': ('so', 'batters_faced'), 'bb_pct': ('bb', 'batters_faced'),
            'k_bb_pct': ('so', 'bb', 'batters_faced'), 'strike_pct': ('strikes', 'pitches'),
            'pitches_per_inning': ('pitches', 'outs')}
    for metric, required in dependencies.items():
        if any(values[key] is None for key in required):
            totals[metric] = None
    return totals


def player_game_lines(players, *, start_date=None, end_date=None, as_of=None, split='all'):
    """Read valid lines in bounded batches; dates use business time, never future data."""
    if split not in SPLITS:
        raise ValueError('Unknown statistical split.')
    players = list(players)
    output = {p.pk: {'hitting': [], 'pitching': []} for p in players}
    through = min(as_of or clock.localdate(), clock.localdate())
    through = min(through, end_date) if end_date else through
    scopes = defaultdict(list)
    for player in players:
        scopes[player.season, player.real_team.sport].append(player)
    for (season, sport), group in scopes.items():
        first = max(start_date or dt.date(season, 1, 1), dt.date(season, 1, 1))
        last = min(through, dt.date(season, 12, 31))
        if first > last:
            continue
        members = dict(ConferenceMembership.objects.filter(season=season, sport=sport,
            team__sport=sport, conference__is_sample=False).exclude(team__conference__is_sample=True)
            .values_list('team_id', 'conference_id'))
        samples = set(RealTeam.objects.filter(sport=sport).filter(Q(conference__is_sample=True) |
            Q(conference_memberships__season=season, conference_memberships__conference__is_sample=True))
            .values_list('pk', flat=True))
        indexed = {p.pk: p for p in group if p.real_team_id in members and p.real_team_id not in samples}
        for kind, model, fields, extras in (
            ('hitting', HittingGameLog, HITTING_FIELDS, HITTING_OPTIONAL),
            ('pitching', PitchingGameLog, PITCHING_FIELDS, PITCHING_OPTIONAL),
        ):
            available = {field.name for field in model._meta.fields}
            values = ('player_id', 'game_id', 'game__date', 'game__game_number', 'game__home_team_id',
                      'game__away_team_id', *fields, *(key for key in extras if key in available))
            logs = model.objects.filter(player_id__in=indexed, player__season=season, game__date__range=(first, last),
                game__home_team__sport=sport, game__away_team__sport=sport).exclude(
                    Q(game__home_team_id__in=samples) | Q(game__away_team_id__in=samples) |
                    Q(game__home_team_id=F('game__away_team_id'))).order_by('game__date', 'game__game_number', 'game_id')
            for row in logs.values(*values):
                player = indexed[row['player_id']]
                home, away = row['game__home_team_id'], row['game__away_team_id']
                if player.real_team_id not in (home, away):
                    continue
                at_home = player.real_team_id == home
                opponent_id = away if at_home else home
                conference = members.get(opponent_id) == members[player.real_team_id]
                if ((split == 'home' and not at_home) or (split == 'away' and at_home)
                        or (split == 'conference' and not conference)
                        or (split == 'nonconference' and conference)):
                    continue
                row.update(date=row.pop('game__date'), game_number=row.pop('game__game_number'),
                           opponent_id=opponent_id, home=at_home, conference=conference)
                output[player.pk][kind].append(row)
    return output


def player_totals(players, *, start_date=None, end_date=None, as_of=None, split='all'):
    """Aggregate in SQL so a catalog page does not load a season of appearance rows."""
    if split not in SPLITS:
        raise ValueError('Unknown statistical split.')
    players = list(players)
    output = {p.pk: {kind: summarize([], kind, sport=p.real_team.sport)
                    for kind in ('hitting', 'pitching')} for p in players}
    through = min(as_of or clock.localdate(), clock.localdate())
    through = min(through, end_date) if end_date else through
    groups = defaultdict(list)
    for player in players:
        groups[player.season, player.real_team.sport].append(player)
    for (season, sport), group in groups.items():
        first = max(start_date or dt.date(season, 1, 1), dt.date(season, 1, 1))
        last = min(through, dt.date(season, 12, 31))
        if first > last:
            continue
        members = dict(ConferenceMembership.objects.filter(season=season, sport=sport,
            team__sport=sport, conference__is_sample=False).exclude(team__conference__is_sample=True)
            .values_list('team_id', 'conference_id'))
        samples = set(RealTeam.objects.filter(sport=sport).filter(Q(conference__is_sample=True) |
            Q(conference_memberships__season=season, conference_memberships__conference__is_sample=True))
            .values_list('pk', flat=True))
        indexed = {p.pk: p for p in group if p.real_team_id in members and p.real_team_id not in samples}
        if not indexed:
            continue
        conference_games = Q(pk__in=[])
        if split in ('conference', 'nonconference'):
            for conference_id in set(members.values()):
                teams = [team for team, conf in members.items() if conf == conference_id]
                conference_games |= Q(game__home_team_id__in=teams, game__away_team_id__in=teams)
        for kind, model, fields, extras in (
            ('hitting', HittingGameLog, HITTING_FIELDS, HITTING_OPTIONAL),
            ('pitching', PitchingGameLog, PITCHING_FIELDS, PITCHING_OPTIONAL),
        ):
            available = {field.name for field in model._meta.fields}
            optional = [key for key in extras if key in available]
            logs = model.objects.filter(Q(game__home_team_id=F('player__real_team_id')) |
                Q(game__away_team_id=F('player__real_team_id')), player_id__in=indexed,
                player__season=season, game__date__range=(first, last), game__home_team__sport=sport,
                game__away_team__sport=sport).exclude(Q(game__home_team_id__in=samples) |
                    Q(game__away_team_id__in=samples) | Q(game__home_team_id=F('game__away_team_id')))
            if split == 'home':
                logs = logs.filter(game__home_team_id=F('player__real_team_id'))
            elif split == 'away':
                logs = logs.filter(game__away_team_id=F('player__real_team_id'))
            elif split == 'conference':
                logs = logs.filter(conference_games)
            elif split == 'nonconference':
                logs = logs.exclude(conference_games)
            aggregates = {key + '_known': Count(key) for key in optional}
            aggregates.update({key: Sum(key, output_field=IntegerField()) for key in (*fields, *optional)})
            for raw in logs.order_by().values('player_id').annotate(
                    games=Count('pk'), first_game=Min('game__date'), last_game=Max('game__date'), **aggregates):
                known = {key: raw.get(key + '_known', 0) for key in extras}
                for key in extras:
                    if known[key] != raw['games']:
                        raw[key] = None
                stats = summarize([raw], kind, sport=sport)
                stats.update(games=raw['games'], first_game=raw['first_game'], last_game=raw['last_game'], known_games=known)
                output[raw['player_id']][kind] = stats
    return output


def rolling_series(player, *, kind='hitting', metric='average', window=5, start_date=None, end_date=None, lines=None):
    """One point per appearance, with an accessible raw sample behind each point."""
    if kind not in ('hitting', 'pitching') or type(window) is not int or not 1 <= window <= 30:
        raise ValueError('Choose hitting or pitching and a window of 1–30 appearances.')
    rows = player_game_lines([player], start_date=start_date, end_date=end_date)[player.pk][kind] if lines is None else lines
    result = []
    for index, row in enumerate(rows):
        sample = rows[max(0, index + 1 - window):index + 1]
        stats = summarize(sample, kind, sport=player.real_team.sport)
        value = stats.get(metric)
        result.append({'date': row['date'].isoformat(), 'game_id': row['game_id'], 'game_number': row['game_number'],
                       'value': value, 'games': len(sample), 'ab': stats.get('ab'), 'outs': stats.get('outs')})
    return result
