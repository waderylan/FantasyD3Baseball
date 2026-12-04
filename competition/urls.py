from django.contrib.auth import views as auth_views
from django.urls import path

from . import views
from .auth import AccountLoginView

app_name = 'competition'
urlpatterns = [
    path('', views.leagues, name='leagues'),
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
    path('leagues/<int:league_id>/draft/<str:action>/', views.draft_action, name='draft_action'),
    path('leagues/<int:league_id>/schedule/', views.schedule, name='schedule'),
    path('leagues/<int:league_id>/matchups/<int:matchup_id>/', views.matchup, name='matchup'),
    path('leagues/<int:league_id>/standings/', views.standings_view, name='standings'),
    path('leagues/<int:league_id>/games/', views.games, name='games'),
    path('leagues/<int:league_id>/activity/', views.activity, name='activity'),
    path('leagues/<int:league_id>/settings/', views.settings_view, name='settings'),
    path('leagues/<int:league_id>/team-settings/', views.team_settings, name='team_settings'),
    path('leagues/<int:league_id>/coaches/', views.coaches, name='coaches'),
    path('leagues/<int:league_id>/coaches/<int:coach_id>/<str:action>/', views.coach_action, name='coach_action'),
    path('leagues/<int:league_id>/invitations/<int:invitation_id>/revoke/', views.revoke_invitation, name='revoke_invitation'),
    path('leagues/<int:league_id>/trades/', views.trades, name='trades'),
    path('leagues/<int:league_id>/trades/<int:trade_id>/<str:action>/', views.trade_action, name='trade_action'),
    path('leagues/<int:league_id>/disputes/', views.disputes, name='disputes'),
]
