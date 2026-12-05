"""Signed-in access to shared source rosters, without fantasy ownership data."""
from django import forms
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from decimal import Decimal

from django.db.models import Count, Exists, F, IntegerField, OuterRef, Q, Subquery, Sum
from django.http import QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from fantasy_baseball import clock
from league.models import CLASS_YEAR_CHOICES, Conference, ConferenceMembership, Player, POSITION_CHOICES, RealTeam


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
    class_year = forms.ChoiceField(label='Class', required=False, choices=[('', 'All classes'), *CLASS_YEAR_CHOICES])
    hometown = forms.CharField(label='Hometown', max_length=100, required=False)
    high_school = forms.CharField(label='High school', max_length=100, required=False)
    biography = forms.CharField(label='Biography contains', max_length=100, required=False)
    min_height = forms.DecimalField(label='Minimum height (in)', min_value=36, max_value=100, decimal_places=2, max_digits=5, required=False)
    max_height = forms.DecimalField(label='Maximum height (in)', min_value=36, max_value=100, decimal_places=2, max_digits=5, required=False)
    min_weight = forms.DecimalField(label='Minimum weight (lb)', min_value=40, max_value=600, decimal_places=2, max_digits=6, required=False)
    max_weight = forms.DecimalField(label='Maximum weight (lb)', min_value=40, max_value=600, decimal_places=2, max_digits=6, required=False)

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

    def clean(self):
        data = super().clean()
        for measure in ('height', 'weight'):
            lower, upper = data.get(f'min_{measure}'), data.get(f'max_{measure}')
            if lower is not None and upper is not None and lower > upper:
                self.add_error(f'max_{measure}', 'Maximum must be at least the minimum.')
        return data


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
        players = Player.objects.filter(season=data['season']).filter(Exists(scope)).select_related('real_team', 'profile').annotate(
            catalog_conference=Subquery(scope.values('conference__name')[:1]),
            catalog_conference_slug=Subquery(scope.values('conference__slug')[:1]))
        if data['school']:
            players = players.filter(real_team=data['school'])
        if data['position']:
            players = players.filter(position=data['position'])
        if data['class_year']:
            players = players.filter(class_year=data['class_year'])
        if data['hometown']:
            players = players.filter(profile__hometown__icontains=data['hometown'])
        if data['high_school']:
            players = players.filter(profile__high_school__icontains=data['high_school'])
        if data['biography']:
            players = players.filter(profile__bio__icontains=data['biography'])
        for key, lookup in (('min_height', 'height_inches__gte'), ('max_height', 'height_inches__lte'),
                            ('min_weight', 'weight_lbs__gte'), ('max_weight', 'weight_lbs__lte')):
            if data[key] is not None:
                players = players.filter(**{f'profile__{lookup}': data[key]})
        for word in data['q'].split():
            players = players.filter(Q(first_name__icontains=word) | Q(last_name__icontains=word))
    page = Paginator(players.order_by('last_name', 'first_name', 'real_team__name', 'pk'), 40).get_page(params.get('page'))
    params.pop('page', None)
    clear = QueryDict(mutable=True)
    clear.update({'season': form.cleaned_data.get('season') or clock.current_year(),
                  'sport': form.cleaned_data.get('sport') or ''})
    return render(request, 'competition/player_catalog.html',
        {'form': form, 'page': page, 'query': params.urlencode(), 'clear_url': '?' + clear.urlencode()}, status=200 if form.is_valid() else 400)


def _height_display(value):
    if value is None:
        return ''
    feet = int(value // 12)
    inches = format(value % 12, 'f').rstrip('0').rstrip('.') if value % 12 else '0'
    return f'{feet}\u2032 {inches}\u2033'


def _totals(logs, fields):
    return logs.aggregate(games=Count('pk'), **{field: Sum(field, default=0, output_field=IntegerField()) for field in fields})


class CollegeTeamSeasonForm(forms.Form):
    season = forms.IntegerField(label='Season', min_value=2000, max_value=2100,
                                widget=forms.NumberInput(attrs={'min': 2000, 'max': 2100}))


@never_cache
@login_required
@require_safe
def college_team(request, team_id):
    if getattr(request, 'demo_mode', False):
        return redirect('competition:players', league_id=request.demo_league_id)
    params = request.GET.copy()
    params.setdefault('season', str(clock.current_year()))
    form = CollegeTeamSeasonForm(params)
    if not form.is_valid():
        return render(request, 'competition/college_team.html', {'season_form': form}, status=400)
    season = form.cleaned_data['season']
    membership = get_object_or_404(roster_memberships(season).select_related('team', 'conference'), team_id=team_id)
    team = membership.team
    players = Player.objects.filter(real_team=team, season=season).select_related('real_team', 'profile').order_by('last_name', 'first_name', 'pk')
    page = Paginator(players, 40).get_page(params.get('page'))
    for player in page:
        profile = getattr(player, 'profile', None)
        player.height_display = _height_display(profile.height_inches) if profile else ''
    from .college_schedule import school_games
    from .college_stats import school_statistics
    from .catalog_scope import sample_program_ids
    excluded = sample_program_ids(season, team.sport)
    scheduled, imported = school_games(team, season, excluded_team_ids=excluded)
    statistics = school_statistics(team, season, excluded_team_ids=excluded)
    return render(request, 'competition/college_team.html', {
        'season_form': form, 'school': team, 'school_membership': membership, 'season': season, 'page': page,
        'schedule_page': Paginator(scheduled, 40).get_page(params.get('schedule_page')),
        'imported_page': Paginator(imported, 40).get_page(params.get('imported_page')),
        'statistics': statistics,
        'batters': [{'player': player, 'stats': statistics['batters'][player.pk]} for player in page if player.pk in statistics['batters']],
        'pitchers': [{'player': player, 'stats': statistics['pitchers'][player.pk]} for player in page if player.pk in statistics['pitchers']],
    })


@never_cache
@login_required
@require_safe
def player_profile(request, player_id):
    if getattr(request, 'demo_mode', False):
        return redirect('competition:players', league_id=request.demo_league_id)
    memberships = roster_memberships(OuterRef('season')).filter(team_id=OuterRef('real_team_id'))
    player = get_object_or_404(
        Player.objects.filter(Exists(memberships)).select_related('real_team', 'profile').annotate(
            catalog_conference=Subquery(memberships.values('conference__name')[:1]),
            catalog_conference_slug=Subquery(memberships.values('conference__slug')[:1])), pk=player_id)
    profile = getattr(player, 'profile', None)
    # Shared school game logs only. League-specific corrections and ownership stay inside that league.
    from .catalog_scope import sample_program_ids
    samples = sample_program_ids(player.season, player.real_team.sport)
    game_scope = Q(game__home_team=player.real_team) | Q(game__away_team=player.real_team)
    sport_scope = Q(game__home_team__sport=player.real_team.sport, game__away_team__sport=player.real_team.sport)
    excluded_games = Q(game__home_team_id__in=samples) | Q(game__away_team_id__in=samples) | Q(game__home_team_id=F('game__away_team_id'))
    hitting = player.hitting_logs.filter(game_scope, sport_scope, game__date__year=player.season,
                                         game__date__lte=clock.localdate()).exclude(excluded_games)
    pitching = player.pitching_logs.filter(game_scope, sport_scope, game__date__year=player.season,
                                           game__date__lte=clock.localdate()).exclude(excluded_games)
    batting_totals = _totals(hitting, ('ab', 'runs', 'hits', 'doubles', 'triples', 'hr', 'rbi', 'bb', 'so', 'sb', 'cs', 'hbp'))
    pitching_totals = _totals(pitching, ('outs', 'hits', 'runs', 'er', 'bb', 'so', 'hr', 'win', 'loss', 'save_game'))
    batting_totals['average'] = Decimal(batting_totals['hits']) / batting_totals['ab'] if batting_totals['ab'] else None
    pitching_totals['ip'] = f"{pitching_totals['outs'] // 3}.{pitching_totals['outs'] % 3}"
    # College softball uses seven-inning ERA; college baseball uses nine innings.
    innings = 7 if player.real_team.sport == 'softball' else 9
    pitching_totals['era'] = Decimal(pitching_totals['er'] * innings * 3) / pitching_totals['outs'] if pitching_totals['outs'] else None
    related = ('game__away_team', 'game__home_team')
    hitting_page = Paginator(hitting.select_related(*related).order_by('-game__date', '-game__game_number', '-pk'), 40).get_page(request.GET.get('hpage'))
    pitching_page = Paginator(pitching.select_related(*related).order_by('-game__date', '-game__game_number', '-pk'), 40).get_page(request.GET.get('ppage'))
    return render(request, 'competition/player_profile.html', {
        'player': player, 'profile': profile, 'height_display': _height_display(profile.height_inches) if profile else '',
        'batting_totals': batting_totals, 'pitching_totals': pitching_totals,
        'hitting_page': hitting_page, 'pitching_page': pitching_page,
    })
