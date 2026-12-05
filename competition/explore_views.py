"""Signed-in directories of verified annual college programs and conferences."""
from django import forms
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from fantasy_baseball import clock
from league.models import Conference
from .catalog_views import roster_memberships


RETAINED_FILTERS = {'conference', 'school', 'position', 'class_year', 'hometown', 'high_school',
                    'biography', 'min_height', 'max_height', 'min_weight', 'max_weight'}


class ExploreForm(forms.Form):
    q = forms.CharField(label='Search', max_length=100, required=False)
    season = forms.IntegerField(min_value=2000, max_value=2100,
        widget=forms.NumberInput(attrs={'min': 2000, 'max': 2100}))
    sport = forms.ChoiceField(required=False, choices=[('', 'All sports'),
        ('baseball', 'Baseball'), ('softball', 'Softball')], widget=forms.HiddenInput)


def _form(request, label):
    params = request.GET.copy()
    params.setdefault('season', str(clock.current_year()))
    form = ExploreForm(params)
    form.fields['q'].label = label
    return form, params


def _memberships(data):
    return roster_memberships(data['season'], data['sport']).select_related('team', 'conference').annotate(
        roster_count=Count('team__players', filter=Q(team__players__season=data['season']), distinct=True))


def _search(memberships, query):
    words = query.split()
    if not words:
        return memberships
    conditions = Q()
    for field in ('team__name', 'team__abbreviation', 'conference__name'):
        field_match = Q()
        for word in words:
            field_match &= Q(**{field + '__icontains': word})
        conditions |= field_match
    return memberships.filter(conditions)


def _source_url(route, season, sport='', **filters):
    query = QueryDict(mutable=True)
    query.update({'season': season, 'sport': sport, **filters})
    return reverse(route) + '?' + query.urlencode()


def _decorate(member, season):
    member.roster_url = reverse('competition:college_team', args=[member.team_id]) + f'?season={season}'
    member.conference_url = reverse('competition:explore_conference', args=[member.conference.slug]) + '?' + QueryDict(
        f'season={season}&sport={member.sport}').urlencode()
    member.players_url = _source_url('competition:player_catalog', season, member.sport,
        school=member.team_id, conference=member.conference.slug)
    return member


def _context(form, params):
    valid = form.is_valid()
    query = params.copy()
    query.pop('page', None)
    clear = QueryDict(mutable=True)
    clear.update({'season': form.cleaned_data.get('season') or clock.current_year(),
                  'sport': form.cleaned_data.get('sport') or ''})
    return {'form': form, 'valid': valid, 'query': query.urlencode(),
        'retained_filters': [(key, value) for key in RETAINED_FILTERS for value in params.getlist(key)],
        'clear_url': '?' + clear.urlencode()}


@never_cache
@login_required
@require_safe
def explore_teams(request):
    if getattr(request, 'demo_mode', False):
        return redirect('competition:players', league_id=request.demo_league_id)
    form, params = _form(request, 'Team name')
    context = _context(form, params)
    if form.is_valid():
        data = form.cleaned_data
        teams = _search(_memberships(data), data['q']).order_by('team__name', 'sport', 'team_id')
        page = Paginator(teams, 40).get_page(params.get('page'))
        page.object_list = [_decorate(member, data['season']) for member in page]
        context.update(page=page, season=data['season'])
    return render(request, 'competition/explore_teams.html', context, status=200 if form.is_valid() else 400)


@never_cache
@login_required
@require_safe
def explore_conferences(request):
    if getattr(request, 'demo_mode', False):
        return redirect('competition:players', league_id=request.demo_league_id)
    form, params = _form(request, 'Conference name')
    context = _context(form, params)
    if form.is_valid():
        data = form.cleaned_data
        members = _memberships(data)
        for word in data['q'].split():
            members = members.filter(Q(conference__name__icontains=word) | Q(conference__slug__icontains=word))
        groups = {}
        for member in members:
            row = groups.setdefault(member.conference_id, {'conference': member.conference,
                'programs': 0, 'roster_teams': 0, 'players': 0, 'baseball': 0, 'softball': 0,
                'url': reverse('competition:explore_conference', args=[member.conference.slug]) + '?' +
                    QueryDict(f'season={data["season"]}&sport={data["sport"]}').urlencode()})
            row['programs'] += 1
            row['roster_teams'] += bool(member.roster_count)
            row['players'] += member.roster_count
            row[member.sport] += 1
        page = Paginator(sorted(groups.values(), key=lambda row: (row['conference'].name.casefold(), row['conference'].pk)), 40).get_page(params.get('page'))
        context.update(page=page, season=data['season'])
    return render(request, 'competition/explore_conferences.html', context, status=200 if form.is_valid() else 400)


@never_cache
@login_required
@require_safe
def explore_conference(request, conference_slug):
    if getattr(request, 'demo_mode', False):
        return redirect('competition:players', league_id=request.demo_league_id)
    form, params = _form(request, 'Team name')
    context = _context(form, params)
    if form.is_valid():
        data = form.cleaned_data
        members = _memberships(data)
        conference = get_object_or_404(Conference.objects.filter(
            pk__in=roster_memberships(data['season']).values('conference_id')), slug=conference_slug)
        members = members.filter(conference=conference)
        coverage = list(members)
        counts = {'programs': len(coverage), 'players': sum(member.roster_count for member in coverage)}
        teams = _search(members, data['q']).order_by('team__name', 'sport', 'team_id')
        page = Paginator(teams, 40).get_page(params.get('page'))
        page.object_list = [_decorate(member, data['season']) for member in page]
        context.update(page=page, season=data['season'], conference=conference, coverage=counts,
            players_url=_source_url('competition:player_catalog', data['season'], data['sport'], conference=conference.slug))
    return render(request, 'competition/explore_conference.html', context, status=200 if form.is_valid() else 400)
