from django.urls import path

from .draft_clock_views import clock_settings


urlpatterns = [path('leagues/<int:league_id>/draft-clock/', clock_settings, name='draft_clock_settings')]
