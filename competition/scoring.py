"""Decimal scoring from shared raw statistics and league-local corrections."""
import datetime
from collections import defaultdict
from decimal import Decimal
from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.db.models import Count
from django.utils import timezone
from fantasy_baseball import clock as domain_clock

from league.models import HittingGameLog, PitchingGameLog, RealGame
from .models import CoachLineup, Lineup, StatOverride, default_scoring


def hitting_points(log, weights):
    singles = log.hits - log.doubles - log.triples - log.hr
    return (Decimal(singles) * weights['single'] + Decimal(log.doubles) * weights['double']
            + Decimal(log.triples) * weights['triple'] + Decimal(log.hr) * weights['hr']
            + Decimal(log.rbi) * weights['rbi'] + Decimal(log.runs) * weights['run']
            + Decimal(log.bb) * weights['bb'] + Decimal(log.sb) * weights['sb']
            + Decimal(log.cs) * weights['cs'] + Decimal(log.hbp) * weights['hbp']
            + Decimal(log.so) * weights['so_hitting'])


def pitching_points(log, weights):
    return (Decimal(log.outs) * weights['ip_out'] + Decimal(log.so) * weights['so_pitching']
            + Decimal(log.er) * weights['er'] + Decimal(log.hits) * weights['hit_against']
            + Decimal(log.bb) * weights['bb_pitching'] + Decimal(int(log.win)) * weights['win']
            + Decimal(int(log.loss)) * weights['loss'] + Decimal(int(log.save_game)) * weights['save_pts'])


def _weights(league):
    return {key: Decimal(str(value)) for key, value in {**default_scoring(), **league.scoring}.items()}


def _period(league, start_date, end_date):
    start = max(start_date or datetime.date(league.season, 1, 1), datetime.date(league.season, 1, 1))
    end = min(end_date or datetime.date(league.season, 12, 31), datetime.date(league.season, 12, 31))
    return start, end


def player_points(player, league, start_date=None, end_date=None, excluded_dates=()):
    """Sum both hitting and pitching; no position gate or shared point cache."""
    return player_point_totals([player], league, start_date, end_date, excluded_dates)[player.pk]


def player_point_totals(players, league, start_date=None, end_date=None, excluded_dates=()):
    """Score a player page in three queries, including league-local overrides."""
    players = list(players)
    totals = {player.pk: Decimal('0') for player in players}
    player_ids = [player.pk for player in players if player.season == league.season]
    start, end = _period(league, start_date, end_date)
    if start > end or not player_ids:
        return totals
    for player_id, date, points in _player_game_points(player_ids, league, start, end, excluded_dates):
        totals[player_id] += points
    return totals


def _player_game_points(player_ids, league, start, end, excluded_dates=()):
    """Merge raw logs and league corrections once, retaining dates for each week."""
    weights = _weights(league)
    filters = {'player_id__in': player_ids, 'player__season': league.season,
               'player__real_team__sport': league.sport, 'game__date__range': (start, end)}
    overrides = {(item['player_id'], item['game_id'], item['stat_type']): item
                 for item in StatOverride.objects.filter(league=league, **filters)
                 .exclude(game__date__in=excluded_dates)
                 .values('player_id', 'game_id', 'stat_type', 'data', 'game__date')}
    for kind, model, calc in (('hitting', HittingGameLog, hitting_points), ('pitching', PitchingGameLog, pitching_points)):
        logs = model.objects.filter(**filters).exclude(game__date__in=excluded_dates).select_related('game')
        for log in logs:
            override = overrides.pop((log.player_id, log.game_id, kind), None)
            data = SimpleNamespace(**override['data']) if override is not None else log
            yield log.player_id, log.game.date, calc(data, weights)
    for (player_id, game_id, kind), override in overrides.items():
        calc = hitting_points if kind == 'hitting' else pitching_points
        yield player_id, override['game__date'], calc(SimpleNamespace(**override['data']), weights)


def coach_points(coach, league, start_date=None, end_date=None, excluded_dates=()):
    return coach_point_totals([coach], league, start_date, end_date, excluded_dates)[coach.pk]


def coach_point_totals(coaches, league, start_date=None, end_date=None, excluded_dates=()):
    """Score program and historical named staff together in one game query."""
    coaches = list(coaches)
    totals = {coach.pk: Decimal('0') for coach in coaches}
    start, end = _period(league, start_date, end_date)
    if start > end or not coaches:
        return totals
    wins = dict(RealGame.objects.filter(winner_id__in={coach.real_team_id for coach in coaches},
        winner__sport=league.sport, date__range=(start, end)).exclude(date__in=excluded_dates)
        .values('winner_id').annotate(wins=Count('pk')).values_list('winner_id', 'wins'))
    weight = _weights(league)['coach_win']
    return {coach.pk: Decimal(wins.get(coach.real_team_id, 0)) * weight for coach in coaches}


def team_week_breakdown(team, week):
    if team.league_id != week.league_id:
        raise ValidationError('This team and week belong to different leagues.')
    if week.start_date <= domain_clock.localdate() and week.locked_at is None:
        from .services import freeze_week
        freeze_week(week)
        week.refresh_from_db()
    if week.locked_at:
        entries = Lineup.objects.filter(team=team, week=week, player__isnull=False).exclude(slot_type='BN').select_related('player', 'player__real_team')
        coach_entry = CoachLineup.objects.filter(team=team, week=week).select_related('coach').first()
    else:
        entries = team.roster.filter(released_at__isnull=True).exclude(slot_type='BN').select_related('player', 'player__real_team')
        coach_entry = team.coach_roster.filter(released_at__isnull=True).select_related('coach').first()
    entries = list(entries)
    totals = player_point_totals([entry.player for entry in entries], team.league, week.start_date, week.end_date, excluded_dates=week.excluded_dates)
    result = []
    for entry in entries:
        points = totals[entry.player_id]
        result.append({'player': entry.player, 'coach': None, 'slot_type': entry.slot_type, 'slot_number': entry.slot_number, 'points': points})
    if coach_entry is not None and coach_entry.coach_id is not None:
        result.append({'player': None, 'coach': coach_entry.coach, 'slot_type': 'HC', 'slot_number': 1,
                       'points': coach_points(coach_entry.coach, team.league, week.start_date, week.end_date, excluded_dates=week.excluded_dates)})
    return result


def team_week_points(team, week):
    return sum((row['points'] for row in team_week_breakdown(team, week)), Decimal('0'))


def _frozen_week_totals(league, weeks, team_ids):
    """Score completed snapshots with six reads, regardless of team/week count.

    Freezing remains the caller's responsibility: a missing or empty snapshot
    must never fall back to a team's current roster.
    """
    totals = defaultdict(lambda: Decimal('0'))
    if not weeks:
        return totals
    week_ids = [week.pk for week in weeks]
    entries = list(Lineup.objects.filter(week__league=league, week_id__in=week_ids,
                                        team_id__in=team_ids, player__isnull=False)
                   .exclude(slot_type='BN').values_list('week_id', 'team_id', 'player_id'))
    coaches = list(CoachLineup.objects.filter(week__league=league, week_id__in=week_ids,
                                             team_id__in=team_ids, coach__real_team__sport=league.sport)
                   .values_list('week_id', 'team_id', 'coach__real_team_id'))
    start, end = _period(league, min(week.start_date for week in weeks), max(week.end_date for week in weeks))
    if start > end:
        return totals
    periods = {week.pk: (*_period(league, week.start_date, week.end_date),
                         {str(date) for date in week.excluded_dates}) for week in weeks}

    def included(week_id, date):
        first, last, excluded = periods[week_id]
        return first <= date <= last and date.isoformat() not in excluded

    player_days = defaultdict(lambda: defaultdict(lambda: Decimal('0')))
    player_ids = {player_id for week_id, team_id, player_id in entries}
    if player_ids:
        for player_id, date, points in _player_game_points(player_ids, league, start, end):
            player_days[player_id][date] += points
    for week_id, team_id, player_id in entries:
        totals[week_id, team_id] += sum((points for date, points in player_days[player_id].items()
                                        if included(week_id, date)), Decimal('0'))
    if coaches:
        coach_wins = defaultdict(list)
        for winner_id, date in RealGame.objects.filter(winner_id__in={real_team_id for week_id, team_id, real_team_id in coaches},
                                                       date__range=(start, end)).values_list('winner_id', 'date'):
            coach_wins[winner_id].append(date)
        weight = _weights(league)['coach_win']
        for week_id, team_id, real_team_id in coaches:
            totals[week_id, team_id] += sum(included(week_id, date) for date in coach_wins[real_team_id]) * weight
    return totals


def standings(league):
    records = {team.pk: {'team': team, 'wins': 0, 'losses': 0, 'ties': 0, 'points_for': Decimal('0'), 'points_against': Decimal('0'), 'pct': Decimal('0')}
               for team in league.teams.all()}
    weeks = list(league.weeks.filter(end_date__lt=domain_clock.localdate(), playoff_round__isnull=True).prefetch_related('matchups'))
    weeks = [week for week in weeks if any(matchup.home_id in records for matchup in week.matchups.all())]
    for week in weeks:
        if week.locked_at is None:
            from .services import freeze_week
            freeze_week(week)
    totals = _frozen_week_totals(league, weeks, records)
    for week in weeks:
        for matchup in week.matchups.all():
            home = records.get(matchup.home_id)
            away = records.get(matchup.away_id)
            if home is None:
                continue
            hp = totals[week.pk, matchup.home_id]
            home['points_for'] += hp
            # Count the week's points for tiebreakers, while a bye contributes
            # no played game, win, loss, tie, or points against.
            if away is None:
                continue
            ap = totals[week.pk, matchup.away_id]
            home['points_against'] += ap
            away['points_for'] += ap
            away['points_against'] += hp
            if hp == ap:
                home['ties'] += 1
                away['ties'] += 1
            elif hp > ap:
                home['wins'] += 1
                away['losses'] += 1
            else:
                away['wins'] += 1
                home['losses'] += 1
    for row in records.values():
        played = row['wins'] + row['losses'] + row['ties']
        row['pct'] = (Decimal(row['wins']) + Decimal(row['ties']) / 2) / played if played else Decimal('0')
    return sorted(records.values(), key=lambda row: (-row['pct'], -row['points_for'], row['team'].name))
