"""Public catalog coverage and explicitly listed leagues."""
from collections import defaultdict

from django.db.models import Count, Q
from django.shortcuts import redirect, render
from django.utils import timezone
from fantasy_baseball import clock as domain_clock
from django.views.decorators.http import require_safe

from league.models import ConferenceMembership, Player, RealGame


SPORTS = (('baseball', 'Baseball'), ('softball', 'Softball'))


def catalog_coverage(params):
    sport = params.get('sport', 'baseball')
    if sport not in dict(SPORTS):
        sport = 'baseball'
    # A historical membership, not a school's current conference, determines scope.
    memberships = ConferenceMembership.objects.filter(sport=sport, team__sport=sport, conference__is_sample=False)
    seasons = sorted(set(memberships.values_list('season', flat=True)) |
                     set(Player.objects.filter(real_team__sport=sport, real_team__conference__is_sample=False).values_list('season', flat=True)), reverse=True)
    default_season = seasons[0] if seasons else domain_clock.localdate().year
    raw_season = params.get('season', '')
    season = int(raw_season) if (raw_season.isascii() and raw_season.isdigit() and
                                len(raw_season) == 4 and 2000 <= int(raw_season) <= 2100) else default_season
    if season not in seasons:
        seasons = sorted([*seasons, season], reverse=True)
    memberships = list(memberships.filter(season=season).values(
        'team_id', 'conference_id', 'conference__name', 'conference__slug'))
    conferences = sorted({(m['conference__slug'], m['conference__name']) for m in memberships}, key=lambda item: item[1])
    selected_conference = params.get('conference', '')[:100]
    if selected_conference:
        memberships = [m for m in memberships if m['conference__slug'] == selected_conference]
    team_ids = {m['team_id'] for m in memberships}
    roster_counts = {row['real_team_id']: row for row in Player.objects.filter(season=season, real_team_id__in=team_ids)
                     .order_by().values('real_team_id').annotate(total=Count('pk'), pending=Count('pk', filter=Q(position='UNK')))}
    player_counts = {team_id: row['total'] for team_id, row in roster_counts.items()}
    # Merely importing a schedule or game shell must not claim statistical coverage.
    games = RealGame.objects.filter(
        date__year=season, home_team__sport=sport, away_team__sport=sport,
    ).filter(Q(home_team_id__in=team_ids) | Q(away_team_id__in=team_ids)).filter(
        Q(hitting_logs__player__season=season, hitting_logs__player__real_team__sport=sport) |
        Q(pitching_logs__player__season=season, pitching_logs__player__real_team__sport=sport)
    ).order_by().values('pk', 'home_team_id', 'away_team_id', 'date').distinct()
    rows = {}
    team_conferences = defaultdict(set)
    for membership in memberships:
        key = membership['conference_id']
        rows.setdefault(key, {'name': membership['conference__name'], 'slug': membership['conference__slug'],
                              'teams': 0, 'roster_teams': 0, 'players': 0, 'pending_positions': 0, 'game_ids': set(), 'latest_game': None})
        row = rows[key]
        row['teams'] += 1
        count = player_counts.get(membership['team_id'], 0)
        row['roster_teams'] += bool(count)
        row['players'] += count
        row['pending_positions'] += roster_counts.get(membership['team_id'], {}).get('pending', 0)
        team_conferences[membership['team_id']].add(key)
    game_ids = set()
    latest_game = None
    for game in games:
        game_ids.add(game['pk'])
        latest_game = max(latest_game, game['date']) if latest_game else game['date']
        for key in team_conferences[game['home_team_id']] | team_conferences[game['away_team_id']]:
            row = rows[key]
            row['game_ids'].add(game['pk'])
            row['latest_game'] = max(row['latest_game'], game['date']) if row['latest_game'] else game['date']
    for row in rows.values():
        row['games'] = len(row.pop('game_ids'))
    return {'sport': sport, 'sport_label': dict(SPORTS)[sport], 'sports': SPORTS, 'season': season,
            'seasons': seasons, 'conference': selected_conference, 'conferences': conferences,
            'unknown_conference': bool(selected_conference and selected_conference not in dict(conferences)),
            'coverage_rows': sorted(rows.values(), key=lambda row: row['name']),
            'catalog': {'conferences': len(rows), 'teams': len(team_ids), 'roster_teams': len(player_counts),
                        'players': sum(player_counts.values()), 'pending_positions': sum(row['pending'] for row in roster_counts.values()),
                        'games': len(game_ids), 'latest_game': latest_game}}


@require_safe
def landing(request):
    if request.user.is_authenticated:
        return redirect('competition:leagues')
    from .discovery_views import listed_leagues
    return render(request, 'competition/landing.html', {
        **catalog_coverage(request.GET), 'public_leagues': listed_leagues({})[:6],
    })


@require_safe
def coverage(request):
    return render(request, 'competition/coverage.html', catalog_coverage(request.GET))
