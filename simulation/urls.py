from django.urls import path

from . import views

app_name = 'simulation'
urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('setup/', views.configure, name='configure'),
    path('action/<str:action>/', views.action, name='action'),
    path('view-as/', views.view_as, name='view_as'),
    path('days/<int:day_id>/', views.day_detail, name='day'),
    path('days/<int:day_id>/report/', views.day_report, name='day_report'),
]
