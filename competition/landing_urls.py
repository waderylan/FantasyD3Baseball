"""Include before the member URL patterns, inside the competition namespace."""
from django.urls import path

from . import landing_views


urlpatterns = [
    path('', landing_views.landing, name='landing'),
    path('coverage/', landing_views.coverage, name='coverage'),
]
