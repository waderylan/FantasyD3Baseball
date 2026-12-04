from django.urls import path
from . import waiver_views as views

urlpatterns = [
    path('leagues/<int:league_id>/waivers/', views.waiver_page, name='waivers'),
    path('leagues/<int:league_id>/waivers/claim/', views.waiver_submit, name='waiver_submit'),
    path('leagues/<int:league_id>/waivers/open/', views.waiver_open, name='waiver_open'),
    path('leagues/<int:league_id>/waivers/claims/<int:claim_id>/<str:action>/', views.waiver_claim_action, name='waiver_claim_action'),
    path('leagues/<int:league_id>/waivers/rounds/<int:round_id>/<str:action>/', views.waiver_round_action, name='waiver_round_action'),
]
