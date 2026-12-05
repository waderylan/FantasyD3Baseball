"""Include before the member URL patterns, inside the competition namespace."""
from django.urls import path

from . import catalog_views, discovery_views, explore_views, game_catalog_views, landing_views
from .research_urls import urlpatterns as research_patterns


urlpatterns = [
    path('', landing_views.landing, name='landing'),
    path('coverage/', landing_views.coverage, name='coverage'),
    path('players/', catalog_views.player_catalog, name='player_catalog'),
    path('explore/teams/', explore_views.explore_teams, name='explore_teams'),
    path('explore/conferences/', explore_views.explore_conferences, name='explore_conferences'),
    path('explore/conferences/<slug:conference_slug>/', explore_views.explore_conference, name='explore_conference'),
    path('players/<int:player_id>/', catalog_views.player_profile, name='player_profile'),
    path('schools/<int:team_id>/', catalog_views.college_team, name='college_team'),
    path('college-games/<int:game_id>/', game_catalog_views.college_game, name='college_game'),
    path('public-leagues/', discovery_views.public_leagues, name='public_leagues'),
    path('public-leagues/<int:league_id>/join/', discovery_views.public_join, name='public_join'),
]

urlpatterns += research_patterns
