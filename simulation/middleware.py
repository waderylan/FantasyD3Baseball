"""Bind one committed business instant for each local simulation request."""
import ipaddress
from urllib.parse import urlsplit

from django.conf import settings
from django.http import HttpResponseForbidden, HttpResponseNotFound
from django.core.exceptions import DisallowedHost

from fantasy_baseball import clock
from simulation.isolation import require_simulation_instance, current_run


class SimulationClockMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not getattr(settings, 'SIMULATION_MODE', False):
            return self.get_response(request)
        require_simulation_instance()
        try:
            local = ipaddress.ip_address(request.META.get('REMOTE_ADDR', '')).is_loopback
            host = urlsplit('//' + request.get_host()).hostname
            local = local and host in {'localhost', '127.0.0.1', '::1'}
        except (ValueError, DisallowedHost):
            local = False
        if not local:
            return HttpResponseForbidden('Simulation access requires a local connection.')
        if request.path_info == '/demo' or request.path_info.startswith('/demo/'):
            return HttpResponseNotFound('Sample demo data is unavailable in live-source simulations.')
        run = current_run()
        request.simulation_run = run
        request.simulation_current_at = run.current_at if run else None
        if run is None:
            return self.get_response(request)
        with clock.bind(run.current_at):
            return self.get_response(request)
