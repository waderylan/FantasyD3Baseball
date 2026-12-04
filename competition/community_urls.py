from django.urls import path
from . import community_views as views

urlpatterns = [
    path('leagues/<int:league_id>/inbox/', views.inbox, name='inbox'),
    path('leagues/<int:league_id>/inbox/read/', views.read_notifications, name='read_notifications'),
    path('leagues/<int:league_id>/trade-block/', views.trade_board, name='trade_block'),
]
