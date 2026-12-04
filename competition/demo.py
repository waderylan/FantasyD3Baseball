"""Public demo selection. Session values never establish private membership."""
from django.http import Http404

from .models import League, LeaguePolicy

SESSION_LEAGUE = 'demo_league_id'
SESSION_TEAM = 'demo_team_id'
SAFE_METHODS = {'GET', 'HEAD', 'OPTIONS'}


def is_demo_league(league):
    return LeaguePolicy.objects.filter(league_id=league.pk, is_demo=True).exists()


def demo_leagues():
    return League.objects.filter(policy__is_demo=True).order_by('sport', 'pk')


def _session_id(value):
    # bool is an int subclass; reject it along with strings and malformed values.
    if type(value) is not int or value < 1:
        raise Http404('Demo selection not found.')
    return value


def session_demo_league(request):
    if SESSION_LEAGUE not in request.session:
        if SESSION_TEAM in request.session:
            raise Http404('Demo selection not found.')
        return None
    league_id = _session_id(request.session[SESSION_LEAGUE])
    league = demo_leagues().filter(pk=league_id).first()
    if league is None:
        raise Http404('Demo selection not found.')
    if SESSION_TEAM in request.session:
        team_id = _session_id(request.session[SESSION_TEAM])
        if not league.teams.filter(pk=team_id).exists():
            raise Http404('Demo selection not found.')
    return league


def resolve_demo_team(request, league):
    """Return a public viewing team without changing authentication or membership."""
    if not is_demo_league(league):
        raise Http404('Demo league not found.')
    selected = session_demo_league(request)
    team = None
    if selected and selected.pk == league.pk and SESSION_TEAM in request.session:
        team = league.teams.filter(pk=request.session[SESSION_TEAM]).first()
    team = team or league.teams.order_by('pk').first()
    if team is None:
        raise Http404('Demo teams are not available.')
    request.demo_mode = True
    request.demo_league_id = league.pk
    return team
