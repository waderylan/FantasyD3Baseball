from django.urls import path
from . import playoff_views

urlpatterns = [
    path('leagues/<int:league_id>/playoffs/', playoff_views.playoffs_view, name='playoffs'),
    path('leagues/<int:league_id>/playoffs/<int:match_id>/resolve/', playoff_views.resolve_tie_view, name='playoff_resolve'),
]
