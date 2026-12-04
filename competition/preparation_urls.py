from django.urls import path

from . import preparation_views


urlpatterns = [
    path('leagues/<int:league_id>/preparation/', preparation_views.preparation, name='preparation'),
    path('leagues/<int:league_id>/preparation/<int:player_id>/<str:action>/', preparation_views.preparation_action, name='preparation_action'),
    path('leagues/<int:league_id>/autopick/', preparation_views.autopick_action, name='autopick'),
]
