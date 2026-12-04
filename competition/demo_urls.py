from django.urls import path

from . import demo_views

app_name = 'demo'
urlpatterns = [
    path('', demo_views.landing, name='landing'),
    path('switch/', demo_views.switch, name='switch'),
    path('exit/', demo_views.exit_demo, name='exit'),
]
