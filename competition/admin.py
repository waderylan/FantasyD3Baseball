from django.contrib import admin

from .models import (Activity, CoachLineup, CoachRosterEntry, Draft, DraftPick,
                     Invitation, League, Lineup, Matchup, RosterEntry, StatDispute,
                     StatOverride, Team, Trade, TradeItem, Week)


@admin.register(League)
class LeagueAdmin(admin.ModelAdmin):
    list_display = ['name', 'season', 'commissioner', 'status']
    list_filter = ['season', 'status']
    search_fields = ['name', 'commissioner__username']
    filter_horizontal = ['conferences']


@admin.register(Team)
class TeamAdmin(admin.ModelAdmin):
    list_display = ['name', 'league', 'owner']
    list_filter = ['league']
    search_fields = ['name', 'owner__username']


for model in [Activity, CoachLineup, CoachRosterEntry, Draft, DraftPick, Invitation,
              Lineup, Matchup, RosterEntry, StatDispute, StatOverride, Trade, TradeItem, Week]:
    admin.site.register(model)
