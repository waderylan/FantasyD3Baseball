"""Signed-in access to shared source rosters, without fantasy ownership data."""
from django import forms
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Exists, F, OuterRef, Q, Subquery
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from fantasy_baseball import clock
from league.models import Conference, ConferenceMembership, Player, POSITION_CHOICES, RealTeam


def roster_memberships(season, sport=''):
    memberships = ConferenceMembership.objects.filter(
        season=season, conference__is_sample=False, sport=F('team__sport'),
    ).exclude(team__conference__is_sample=True)
    return memberships.filter(sport=sport) if sport else memberships


class PlayerCatalogForm(forms.Form):
    q = forms.CharField(label='Player name', max_length=100, required=False)
    season = forms.IntegerField(min_value=2000, max_value=2100,
                                widget=forms.NumberInput(attrs={'min': 2000, 'max': 2100}))
    sport = forms.ChoiceField(required=False, choices=[('', 'Both sports'),
        ('baseball', 'Baseball'), ('softball', 'Softball')])
    conference = forms.ModelChoiceField(queryset=Conference.objects.none(), to_field_name='slug',
                                         required=False, empty_label='All conferences')
    school = forms.ModelChoiceField(queryset=RealTeam.objects.none(), required=False, empty_label='All schools')
    position = forms.ChoiceField(required=False, choices=[('', 'All positions'), *POSITION_CHOICES])

    def __init__(self, data):
        super().__init__(data)
        raw_season = data.get('season', '')
        season = int(raw_season) if raw_season.isascii() and raw_season.isdigit() and len(raw_season) == 4 else clock.current_year()
        sport = data.get('sport', '')
        sport = sport if sport in {'baseball', 'softball'} else ''
        memberships = roster_memberships(season, sport)
        self.fields['conference'].queryset = Conference.objects.filter(
            pk__in=memberships.values('conference_id')).order_by('name')
        conference = data.get('conference', '')[:100]
        if conference:
            memberships = memberships.filter(conference__slug=conference)
        self.fields['school'].queryset = RealTeam.objects.filter(
            pk__in=memberships.values('team_id')).order_by('name', 'sport')


@never_cache
@login_required
@require_safe
def player_catalog(request):
    if getattr(request, 'demo_mode', False):
        return redirect('competition:players', league_id=request.demo_league_id)
    params = request.GET.copy()
    params.setdefault('season', str(clock.current_year()))
    form = PlayerCatalogForm(params)
    players = Player.objects.none()
    if form.is_valid():
        data = form.cleaned_data
        memberships = roster_memberships(data['season'], data['sport'])
        if data['conference']:
            memberships = memberships.filter(conference=data['conference'])
        scope = memberships.filter(team_id=OuterRef('real_team_id'))
        players = Player.objects.filter(season=data['season']).filter(Exists(scope)).select_related('real_team').annotate(
            catalog_conference=Subquery(scope.values('conference__name')[:1]))
        if data['school']:
            players = players.filter(real_team=data['school'])
        if data['position']:
            players = players.filter(position=data['position'])
        for word in data['q'].split():
            players = players.filter(Q(first_name__icontains=word) | Q(last_name__icontains=word))
    page = Paginator(players.order_by('last_name', 'first_name', 'real_team__name', 'pk'), 40).get_page(params.get('page'))
    params.pop('page', None)
    return render(request, 'competition/player_catalog.html',
        {'form': form, 'page': page, 'query': params.urlencode()}, status=200 if form.is_valid() else 400)
