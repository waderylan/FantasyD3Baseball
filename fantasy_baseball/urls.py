from django.contrib import admin
from django.urls import include, path
from league import api_views

urlpatterns = [
    path('simulation/', include('simulation.urls')),
    path('demo/', include('competition.demo_urls')),
    path('admin/', admin.site.urls),
    path('api/ingest/', api_views.ingest, name='ingest'),
    path('api/ingest/schedule/', api_views.ingest_schedule, name='ingest_schedule'),
    path('', include('competition.urls')),
]
