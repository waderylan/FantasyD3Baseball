"""Decimal scoring from shared raw statistics and league-local corrections."""
import datetime
from decimal import Decimal
from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone

from league.models import HittingGameLog, PitchingGameLog, RealGame
from .models import CoachLineup, Lineup, RosterEntry, StatOverride, default_scoring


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
    start, end = _period(league, start_date, end_date)
    if start > end or player.season != league.season:
        return Decimal('0')
    weights = _weights(league)
    total = Decimal('0')
    for kind, model, calc in (('hitting', HittingGameLog, hitting_points), ('pitching', PitchingGameLog, pitching_points)):
        overrides = {item.game_id: item.data for item in StatOverride.objects.filter(league=league, player=player, stat_type=kind, game__date__range=(start, end)).exclude(game__date__in=excluded_dates)}
        logs = model.objects.filter(player=player, game__date__range=(start, end)).exclude(game__date__in=excluded_dates)
        seen = set()
        for log in logs:
            seen.add(log.game_id)
            data = overrides.get(log.game_id)
            total += calc(SimpleNamespace(**data) if data is not None else log, weights)
        for game_id in overrides.keys() - seen:
            total += calc(SimpleNamespace(**overrides[game_id]), weights)
    return total


def coach_points(coach, league, start_date=None, end_date=None, excluded_dates=()):
    start, end = _period(league, start_date, end_date)
    if start > end:
        return Decimal('0')
    wins = RealGame.objects.filter(winner=coach.real_team, date__range=(start, end)).exclude(date__in=excluded_dates).count()
    return Decimal(wins) * _weights(league)['coach_win']


def team_week_breakdown(team, week):
    if team.league_id != week.league_id:
        raise ValidationError('This team and week belong to different leagues.')
    if week.start_date <= timezone.localdate() and week.locked_at is None:
        from .services import freeze_week
        freeze_week(week)
        week.refresh_from_db()
    if week.locked_at:
        entries = Lineup.objects.filter(team=team, week=week, player__isnull=False).exclude(slot_type='BN').select_related('player', 'player__real_team')
        coach_entry = CoachLineup.objects.filter(team=team, week=week).select_related('coach').first()
    else:
        entries = team.roster.filter(released_at__isnull=True).exclude(slot_type='BN').select_related('player', 'player__real_team')
        coach_entry = team.coach_roster.filter(released_at__isnull=True).select_related('coach').first()
    result = []
    for entry in entries:
        points = player_points(entry.player, team.league, week.start_date, week.end_date, excluded_dates=week.excluded_dates)
        result.append({'player': entry.player, 'coach': None, 'slot_type': entry.slot_type, 'slot_number': entry.slot_number, 'points': points})
    if coach_entry is not None and coach_entry.coach_id is not None:
        result.append({'player': None, 'coach': coach_entry.coach, 'slot_type': 'HC', 'slot_number': 1,
                       'points': coach_points(coach_entry.coach, team.league, week.start_date, week.end_date, excluded_dates=week.excluded_dates)})
    return result


def team_week_points(team, week):
    return sum((row['points'] for row in team_week_breakdown(team, week)), Decimal('0'))


def standings(league):
    records = {team.pk: {'team': team, 'wins': 0, 'losses': 0, 'ties': 0, 'points_for': Decimal('0'), 'points_against': Decimal('0'), 'pct': Decimal('0')}
               for team in league.teams.all()}
    matchups = league.weeks.filter(end_date__lt=timezone.localdate()).prefetch_related('matchups__home', 'matchups__away')
    for week in matchups:
        for matchup in week.matchups.all():
            home = records.get(matchup.home_id)
            away = records.get(matchup.away_id)
            # Byes are not a played game and do not lower win percentage.
            if home is None or away is None:
                continue
            hp, ap = team_week_points(matchup.home, week), team_week_points(matchup.away, week)
            home['points_for'] += hp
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
