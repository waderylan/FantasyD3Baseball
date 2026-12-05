from django.contrib.auth import views as auth_views
from django.urls import path

from . import views
from .auth import AccountLoginView
from . import management_views as management
from . import draft_live

app_name = 'competition'
urlpatterns = [
    path('leagues/', views.leagues, name='leagues'),
    path('register/', views.register, name='register'),
    path('login/', AccountLoginView.as_view(), name='login'),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('account/password/', auth_views.PasswordChangeView.as_view(template_name='competition/password.html', success_url='/'), name='password'),
    path('leagues/create/', views.league_create, name='league_create'),
    path('join/<str:token>/', views.join, name='join'),
    path('leagues/<int:league_id>/', views.overview, name='overview'),
    path('leagues/<int:league_id>/players/', views.players, name='players'),
    path('leagues/<int:league_id>/players/<int:player_id>/', views.player_detail, name='player_detail'),
    path('leagues/<int:league_id>/players/<int:player_id>/<str:action>/', views.player_action, name='player_action'),
    path('leagues/<int:league_id>/rosters/<int:team_id>/', views.roster, name='roster'),
    path('leagues/<int:league_id>/draft/', views.draft_room, name='draft'),
    path('leagues/<int:league_id>/draft-state/', draft_live.draft_state, name='draft_state'),
    path('leagues/<int:league_id>/draft-command/', draft_live.draft_command, name='draft_command'),
    path('leagues/<int:league_id>/draft-research/', draft_live.draft_research, name='draft_research'),
    path('leagues/<int:league_id>/draft/<str:action>/', views.draft_action, name='draft_action'),
    path('leagues/<int:league_id>/schedule/', views.schedule, name='schedule'),
    path('leagues/<int:league_id>/matchups/<int:matchup_id>/', views.matchup, name='matchup'),
    path('leagues/<int:league_id>/standings/', views.standings_view, name='standings'),
    path('leagues/<int:league_id>/games/', views.games, name='games'),
    path('leagues/<int:league_id>/activity/', views.activity, name='activity'),
    path('leagues/<int:league_id>/settings/', views.settings_view, name='settings'),
    path('leagues/<int:league_id>/controls/', management.controls, name='controls'),
    path('leagues/<int:league_id>/manage-teams/', management.manage_teams, name='manage_teams'),
    path('leagues/<int:league_id>/lineup/<int:team_id>/<int:week_id>/', management.correct_lineup, name='correct_lineup'),
    path('leagues/<int:league_id>/draft-undo/', management.undo_pick, name='undo_pick'),
    path('leagues/<int:league_id>/export/', management.export_league, name='export'),
    path('site-admin/', management.site_console, name='site_console'),
    path('site-admin/leagues/<int:league_id>/', management.site_league, name='site_league'),
    path('leagues/<int:league_id>/team-settings/', views.team_settings, name='team_settings'),
    path('leagues/<int:league_id>/coaches/', views.coaches, name='coaches'),
    path('leagues/<int:league_id>/coaches/<int:coach_id>/<str:action>/', views.coach_action, name='coach_action'),
    path('leagues/<int:league_id>/invitations/<int:invitation_id>/revoke/', views.revoke_invitation, name='revoke_invitation'),
    path('leagues/<int:league_id>/trades/', views.trades, name='trades'),
    path('leagues/<int:league_id>/trades/<int:trade_id>/<str:action>/', views.trade_action, name='trade_action'),
    path('leagues/<int:league_id>/disputes/', views.disputes, name='disputes'),
]

from .preparation_urls import urlpatterns as preparation_patterns
urlpatterns += preparation_patterns

from .catalog_request_urls import urlpatterns as catalog_request_patterns
urlpatterns += catalog_request_patterns

from .community_urls import urlpatterns as community_patterns
urlpatterns += community_patterns

from .landing_urls import urlpatterns as landing_patterns
urlpatterns = landing_patterns + urlpatterns

from .draft_clock_urls import urlpatterns as clock_patterns
urlpatterns += clock_patterns
from .waiver_urls import urlpatterns as waiver_patterns
urlpatterns += waiver_patterns
from .playoff_urls import urlpatterns as playoff_patterns
urlpatterns += playoff_patterns

from .stat_feed_urls import urlpatterns as stat_feed_patterns
urlpatterns += stat_feed_patterns
