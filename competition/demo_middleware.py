"""Reject demo writes before endpoint-specific forms and authorization run."""
from django.http import Http404, HttpResponseForbidden

from .demo import SAFE_METHODS, SESSION_LEAGUE, session_demo_league
from .models import LeaguePolicy


class DemoReadOnlyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.demo_mode = False
        request.demo_league_id = None
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        match = request.resolver_match
        # Switching and exiting modify only the visitor's session and retain CSRF.
        if match and match.view_name in {'demo:switch', 'demo:exit'}:
            return None
        try:
            selected = session_demo_league(request)
        except Http404:
            from django.http import HttpResponseNotFound
            return HttpResponseNotFound('Demo selection not found. Exit the demo and try again.')
        if selected:
            request.demo_mode = True
            request.demo_league_id = selected.pk
        if request.method in SAFE_METHODS:
            return None
        league_id = view_kwargs.get('league_id')
        target_is_demo = league_id and LeaguePolicy.objects.filter(league_id=league_id, is_demo=True).exists()
        if selected or target_is_demo:
            return HttpResponseForbidden('Demo mode is read-only. Exit the demo to manage your own leagues.')
        return None
