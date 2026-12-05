"""Explicit, season-aware school links without per-row membership queries."""
from django import template
from django.urls import reverse

from league.models import RealTeam

register = template.Library()


@register.simple_tag(takes_context=True)
def college_roster_url(context, team, season):
    request = context.get('request')
    if (not isinstance(team, RealTeam) or not request or not getattr(request.user, 'is_authenticated', False)
            or getattr(request, 'demo_mode', False) or context.get('demo_mode')):
        return ''
    value = str(season)
    if not value.isascii() or not value.isdigit() or len(value) != 4 or not 2000 <= int(value) <= 2100:
        return ''
    year = int(value)
    cache = getattr(request, '_college_roster_scopes', None)
    if cache is None:
        cache = request._college_roster_scopes = {}
    if year not in cache:
        from competition.catalog_views import roster_memberships
        cache[year] = set(roster_memberships(year).values_list('team_id', flat=True))
    if team.pk not in cache[year]:
        return ''
    return f"{reverse('competition:college_team', args=[team.pk])}?season={year}"
