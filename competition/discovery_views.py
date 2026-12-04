"""Public registration shows league listings, without exposing member content."""
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from . import forms, services
from .models import League


def listed_leagues(params):
    leagues = services.public_leagues().prefetch_related('conferences').order_by('-created_at', 'pk')
    sport = params.get('sport', '')
    if sport in {'baseball', 'softball'}:
        leagues = leagues.filter(sport=sport)
    elif sport:
        return leagues.none()
    season = params.get('season', '')
    if season:
        if len(season) != 4 or not season.isascii() or not season.isdigit():
            return leagues.none()
        leagues = leagues.filter(season=int(season))
    query = params.get('q', '').strip()[:100]
    return leagues.filter(name__icontains=query) if query else leagues


@require_safe
def public_leagues(request):
    leagues = listed_leagues(request.GET)
    query = request.GET.copy()
    query.pop('page', None)
    return render(request, 'competition/public_leagues.html', {
        'page': Paginator(leagues, 12).get_page(request.GET.get('page')),
        'query': query.urlencode(), 'sport': request.GET.get('sport', ''),
        'season_filter': request.GET.get('season', '')[:4], 'search': request.GET.get('q', '')[:100],
    })


@never_cache
@require_http_methods(['GET', 'HEAD', 'POST'])
def public_join(request, league_id):
    league = get_object_or_404(League.objects.filter(visibility='public', commissioner__is_active=True)
        .exclude(policy__is_demo=True).exclude(conferences__is_sample=True)
        .exclude(policy__archived_at__isnull=False).exclude(policy__suspended_at__isnull=False)
        .annotate(team_count=Count('teams')), pk=league_id)
    if request.user.is_authenticated and league.teams.filter(owner=request.user).exists():
        return redirect('competition:overview', league_id=league.pk)
    if request.method == 'POST' and not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    is_open = services.public_leagues().filter(pk=league.pk).exists()
    form = forms.JoinForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        try:
            team = services.public_join_league(league, actor=request.user, **form.cleaned_data)
            return redirect('competition:overview', league_id=team.league_id)
        except ValidationError as exc:
            form.add_error(None, exc)
            is_open = services.public_leagues().filter(pk=league.pk).exists()
    return render(request, 'competition/public_join.html', {
        'listed_league': league, 'form': form, 'is_open': is_open,
        'next': request.path,
    })
