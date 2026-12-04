from django.contrib import admin

from .models import (Activity, CoachLineup, CoachRosterEntry, Draft, DraftPick,
                     Invitation, League, LeaguePolicy, Lineup, Matchup, RosterEntry,
                     SiteAudit, StatDispute, StatOverride, Team, Trade, TradeItem, Week)


class FantasyInspectionAdmin(admin.ModelAdmin):
    """Use the league tools and audited site console for all fantasy mutations."""
    actions = None

    def has_module_permission(self, request):
        return request.user.is_active and request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        return queryset if self.has_view_permission(request) else queryset.none()


@admin.register(League)
class LeagueAdmin(FantasyInspectionAdmin):
    list_display = ['name', 'season', 'commissioner', 'status']
    list_filter = ['season', 'status']
    search_fields = ['name', 'commissioner__username']
    filter_horizontal = ['conferences']


@admin.register(Team)
class TeamAdmin(FantasyInspectionAdmin):
    list_display = ['name', 'league', 'owner']
    list_filter = ['league']
    search_fields = ['name', 'owner__username']


for model in [Activity, CoachLineup, CoachRosterEntry, Draft, DraftPick, Invitation,
              LeaguePolicy, Lineup, Matchup, RosterEntry, SiteAudit, StatDispute,
              StatOverride, Trade, TradeItem, Week]:
    admin.site.register(model, FantasyInspectionAdmin)
