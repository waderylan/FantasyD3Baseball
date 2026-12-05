"""Authenticated school box scores from shared, imported player game logs."""
from django.contrib.auth.decorators import login_required
from django.db.models import F
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from fantasy_baseball import clock
from league.models import RealGame
from .catalog_scope import sample_program_ids
from .catalog_views import roster_memberships


HITTING_FIELDS = ('ab', 'runs', 'hits', 'doubles', 'triples', 'hr', 'rbi', 'bb', 'so', 'sb', 'cs', 'hbp')
PITCHING_FIELDS = ('outs', 'hits', 'runs', 'er', 'bb', 'so', 'hr', 'win', 'loss', 'save_game')


def _row_totals(rows, fields):
    return {field: sum(int(getattr(row, field)) for row in rows) for field in fields}


@never_cache
@login_required
@require_safe
def college_game(request, game_id):
    if getattr(request, 'demo_mode', False):
        return redirect('competition:players', league_id=request.demo_league_id)
    games = RealGame.objects.select_related('home_team', 'away_team').filter(
        date__lte=clock.localdate(), home_team__sport__in=('baseball', 'softball'),
        home_team__sport=F('away_team__sport'),
    ).exclude(home_team_id=F('away_team_id'))
    game = get_object_or_404(games, pk=game_id)
    season, sport = game.date.year, game.home_team.sport
    teams = (game.away_team, game.home_team)
    team_ids = {team.pk for team in teams}
    if sample_program_ids(season, sport).intersection(team_ids):
        raise Http404('Sample games are available only in the demo.')
    eligible_teams = set(roster_memberships(season).values_list('team_id', flat=True))
    if not eligible_teams.intersection(team_ids):
        raise Http404('No verified annual school membership for this game.')
    # Reuse the same complete annual source scope in school identity links.
    request._college_roster_scopes = {season: eligible_teams}
    scope = {'player__season': season, 'player__real_team_id__in': team_ids,
             'player__real_team__sport': sport}
    hitting = list(game.hitting_logs.filter(**scope).select_related('player', 'player__real_team').order_by(
        'player__last_name', 'player__first_name', 'player_id'))
    pitching = list(game.pitching_logs.filter(**scope).select_related('player', 'player__real_team').order_by(
        'player__last_name', 'player__first_name', 'player_id'))
    for row in (*hitting, *pitching):
        row.catalog_player_url = (reverse('competition:player_profile', args=[row.player_id])
            if row.player.real_team_id in eligible_teams else '')
    sides = []
    for team in teams:
        batters = [row for row in hitting if row.player.real_team_id == team.pk]
        pitchers = [row for row in pitching if row.player.real_team_id == team.pk]
        hitting_totals = _row_totals(batters, HITTING_FIELDS)
        pitching_totals = _row_totals(pitchers, PITCHING_FIELDS)
        pitching_totals['ip'] = f"{pitching_totals['outs'] // 3}.{pitching_totals['outs'] % 3}"
        sides.append({'team': team, 'hitting': batters, 'pitching': pitchers,
            'hitting_totals': hitting_totals, 'pitching_totals': pitching_totals})
    return render(request, 'competition/college_game.html', {
        'game': game, 'season': season, 'sport': sport, 'sides': sides})
