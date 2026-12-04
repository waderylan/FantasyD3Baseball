"""Use the meta commissioner permission boundary for every registered admin."""
from django.contrib.admin.apps import AdminConfig


class MetaAdminConfig(AdminConfig):
    default_site = 'fantasy_baseball.admin_site.MetaAdminSite'
