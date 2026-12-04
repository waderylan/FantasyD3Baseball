from django.urls import path

from . import catalog_request_views as views

urlpatterns = [
    path('leagues/<int:league_id>/data-issues/', views.catalog_issues, name='catalog_issues'),
    path('site-admin/data-issues/', views.catalog_issue_queue, name='catalog_issue_queue'),
]
