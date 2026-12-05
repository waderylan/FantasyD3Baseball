"""Shared Explore links retain the selected source filters."""
from django import template
from django.http import QueryDict
from django.urls import reverse

register = template.Library()


def _compatible_filters(request, params, sport):
    """Drop only dependent school/conference choices unavailable in a new sport."""
    query = params.copy()
    if sport == params.get('sport', '') or not (params.get('school') or params.get('conference')):
        return query
    raw_year = str(params.get('season', ''))
    if not raw_year.isascii() or not raw_year.isdigit() or len(raw_year) != 4:
        return query
    year = int(raw_year)
    if not 2000 <= year <= 2100:
        return query
    scopes = getattr(request, '_explore_sport_scopes', None) if request else None
    if scopes is None:
        scopes = {}
        if request:
            request._explore_sport_scopes = scopes
    if year not in scopes:
        from competition.catalog_views import roster_memberships
        scopes[year] = list(roster_memberships(year).values_list('team_id', 'sport', 'conference__slug'))
    members = [row for row in scopes[year] if not sport or row[1] == sport]
    conference = query.get('conference')
    if conference and conference not in {row[2] for row in members}:
        query.pop('conference', None)
        conference = None
    if conference:
        members = [row for row in members if row[2] == conference]
    school = str(query.get('school', ''))
    if school and (not school.isascii() or not school.isdigit() or len(school) > 20
                   or int(school) not in {row[0] for row in members}):
        query.pop('school', None)
    return query


@register.inclusion_tag('competition/partials/explore_navigation.html', takes_context=True)
def explore_controls(context):
    request = context.get('request')
    params = request.GET.copy() if request else QueryDict(mutable=True)
    form = context.get('form')
    if form is not None and 'season' in form.fields:
        params.setdefault('season', str(form['season'].value() or ''))
    match = getattr(request, 'resolver_match', None)
    name = match.url_name if match else 'player_catalog'
    mode = ('teams' if name == 'explore_teams' else 'conferences'
            if name in {'explore_conferences', 'explore_conference'} else 'players')
    routes = [('players', 'Players', 'competition:player_catalog'),
              ('teams', 'Teams', 'competition:explore_teams'),
              ('conferences', 'Conferences', 'competition:explore_conferences')]
    mode_links = []
    for key, label, route in routes:
        query = params.copy()
        query.pop('page', None)
        mode_links.append({'label': label, 'current': key == mode,
            'url': reverse(route) + ('?' + query.urlencode() if query else '')})
    sport_links = []
    for value, label in [('', 'All sports'), ('baseball', 'Baseball'), ('softball', 'Softball')]:
        query = _compatible_filters(request, params, value)
        query.pop('page', None)
        query['sport'] = value
        path = request.path if request else reverse('competition:player_catalog')
        sport_links.append({'label': label, 'value': value, 'current': params.get('sport', '') == value,
                            'url': path + '?' + query.urlencode()})
    return {'mode_links': mode_links, 'sport_links': sport_links}
