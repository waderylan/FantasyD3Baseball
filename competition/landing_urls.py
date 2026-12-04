"""Include before the member URL patterns, inside the competition namespace."""
from django.urls import path

from . import discovery_views, landing_views


urlpatterns = [
    path('', landing_views.landing, name='landing'),
    path('coverage/', landing_views.coverage, name='coverage'),
    path('public-leagues/', discovery_views.public_leagues, name='public_leagues'),
    path('public-leagues/<int:league_id>/join/', discovery_views.public_join, name='public_join'),
]
