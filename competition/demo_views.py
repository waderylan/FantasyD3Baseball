from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_POST

from .demo import SESSION_LEAGUE, SESSION_TEAM, demo_leagues


@require_GET
def landing(request):
    return render(request, 'competition/demo/landing.html', {
        'demo_leagues': demo_leagues().prefetch_related('teams'),
    })


def _posted_id(request, key):
    raw = request.POST.get(key, '')
    if not raw.isascii() or not raw.isdigit() or len(raw) > 18 or int(raw) < 1:
        raise Http404('Demo selection not found.')
    return int(raw)


@require_POST
def switch(request):
    league = demo_leagues().filter(pk=_posted_id(request, 'league_id')).first()
    if league is None:
        raise Http404('Demo league not found.')
    team = league.teams.filter(pk=_posted_id(request, 'team_id')).first()
    if team is None:
        raise Http404('Demo team not found.')
    request.session[SESSION_LEAGUE] = league.pk
    request.session[SESSION_TEAM] = team.pk
    return redirect('competition:overview', league_id=league.pk)


@require_POST
def exit_demo(request):
    request.session.pop(SESSION_LEAGUE, None)
    request.session.pop(SESSION_TEAM, None)
    return redirect('competition:leagues' if request.user.is_authenticated else 'demo:landing')
