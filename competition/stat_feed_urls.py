from django.urls import path

from . import stat_feed_views


urlpatterns = [
    path('stats/feed/', stat_feed_views.feed, name='stat_feed'),
    path('stats/follow/<int:player_id>/', stat_feed_views.follow, name='follow_stat_player'),
    path('stats/searches/save/', stat_feed_views.save_search, name='save_stat_search'),
    path('stats/searches/<int:search_id>/remove/', stat_feed_views.remove_search, name='remove_stat_search'),
    path('stats/alerts/read/', stat_feed_views.mark_read, name='read_stat_alerts'),
    path('stats/leagues/<int:league_id>/players/<int:player_id>/<str:action>/', stat_feed_views.player_action, name='stat_feed_player_action'),
]
