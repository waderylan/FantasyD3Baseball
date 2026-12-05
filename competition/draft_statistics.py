"""League-scoped draft scoring and verified season research adapters."""
import datetime as dt
from decimal import Decimal
from types import SimpleNamespace

from fantasy_baseball import clock
from . import scoring


def has_statistics(line, kind):
    """Published opportunity counts can establish activity when GP is unknown."""
    fields = ('ab', 'bb', 'hbp', 'runs', 'sb') if kind == 'hitting' else ('outs', 'so', 'bb', 'hits', 'batters_faced', 'win', 'loss', 'save_game')
    return bool(line.get('games') or any(line.get(field) for field in fields))


def points_for_stats(stats, league):
    """Apply this league's weights to one verified season's raw totals."""
    weights = scoring._weights(league)
    total = Decimal('0')
    known = False
    for kind, calculate, fields in (
        ('hitting', scoring.hitting_points, ('hits', 'doubles', 'triples', 'hr', 'rbi', 'runs', 'bb', 'sb', 'cs', 'hbp', 'so')),
        ('pitching', scoring.pitching_points, ('outs', 'so', 'er', 'hits', 'bb', 'win', 'loss', 'save_game')),
    ):
        line = stats.get(kind, {})
        if has_statistics(line, kind):
            if any(line.get(field) is None for field in fields):
                return None
            total += calculate(SimpleNamespace(**line), weights)
            known = True
    return total if known else None


def season_statistics(players, league, *, previous=False):
    players = list(players)
    if previous:
        from league.careers import previous_season_statistics
        return previous_season_statistics(players)
    from league.player_statistics import player_totals
    totals = player_totals(players, end_date=min(clock.localdate(), dt.date(league.season, 12, 31)))
    return {player.pk: {'player': player, 'season': league.season, **totals.get(player.pk, {})} for player in players}


