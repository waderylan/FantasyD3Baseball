from django.urls import path

from . import research_views

urlpatterns = [
    path('stats/', research_views.statistics, name='statistics'),
    path('stats/weekly/', research_views.weekly_report, name='weekly_report'),
    path('stats/compare/', research_views.player_comparison, name='player_comparison'),
    path('players/<int:player_id>/analysis/', research_views.player_analysis, name='player_analysis'),
]
