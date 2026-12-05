"""Shared Explore links retain the selected source filters."""
from django import template
from django.http import QueryDict
from django.urls import reverse

register = template.Library()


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
        query = params.copy()
        query.pop('page', None)
        query['sport'] = value
        path = request.path if request else reverse('competition:player_catalog')
        sport_links.append({'label': label, 'current': params.get('sport', '') == value,
                            'url': path + '?' + query.urlencode()})
    return {'mode_links': mode_links, 'sport_links': sport_links}
