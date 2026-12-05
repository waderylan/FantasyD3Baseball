"""Raw imported school statistics, bounded by sport, season and business time."""
from decimal import Decimal

from django.db.models import Count, F, IntegerField, Q, Sum

from fantasy_baseball import clock
from league.models import HittingGameLog, PitchingGameLog


HITTING_FIELDS = ('ab', 'runs', 'hits', 'doubles', 'triples', 'hr', 'rbi', 'bb', 'so', 'sb', 'cs', 'hbp')
PITCHING_FIELDS = ('outs', 'hits', 'runs', 'er', 'bb', 'so', 'hr', 'win', 'loss', 'save_game')


def _batting_rates(stats):
    stats['average'] = Decimal(stats['hits']) / stats['ab'] if stats['ab'] else None
    return stats


def _pitching_rates(stats, innings):
    stats['ip'] = f"{stats['outs'] // 3}.{stats['outs'] % 3}"
    stats['era'] = Decimal(stats['er'] * innings * 3) / stats['outs'] if stats['outs'] else None
    return stats


def _grouped(logs, fields):
    return {row['player_id']: row for row in logs.order_by().values('player_id').annotate(
        games=Count('game_id', distinct=True), **{field: Sum(field, output_field=IntegerField()) for field in fields})}


def school_statistics(team, season, *, excluded_team_ids=None):
    from .catalog_scope import sample_program_ids
    excluded = sample_program_ids(season, team.sport) if excluded_team_ids is None else excluded_team_ids
    scope = {'player__real_team': team, 'player__season': season, 'game__date__year': season,
             'game__date__lte': clock.localdate(), 'game__home_team__sport': team.sport,
             'game__away_team__sport': team.sport}
    participants = Q(game__home_team=team) | Q(game__away_team=team)
    samples = Q(game__home_team_id__in=excluded) | Q(game__away_team_id__in=excluded) | Q(game__home_team_id=F('game__away_team_id'))
    hitting = HittingGameLog.objects.filter(participants, **scope).exclude(samples)
    pitching = PitchingGameLog.objects.filter(participants, **scope).exclude(samples)
    hitting_games = set(hitting.order_by().values_list('game_id', flat=True).distinct())
    pitching_games = set(pitching.order_by().values_list('game_id', flat=True).distinct())
    batters, pitchers = _grouped(hitting, HITTING_FIELDS), _grouped(pitching, PITCHING_FIELDS)
    innings = 7 if team.sport == 'softball' else 9
    batting_totals = _batting_rates({'games': len(hitting_games), **{
        field: sum(row[field] for row in batters.values()) for field in HITTING_FIELDS}})
    pitching_totals = _pitching_rates({'games': len(pitching_games), **{
        field: sum(row[field] for row in pitchers.values()) for field in PITCHING_FIELDS}}, innings)
    for row in batters.values():
        _batting_rates(row)
    for row in pitchers.values():
        _pitching_rates(row, innings)
    return {'games': len(hitting_games | pitching_games), 'batting': batting_totals, 'pitching': pitching_totals,
            'batters': batters, 'pitchers': pitchers}
