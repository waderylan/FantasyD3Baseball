"""The global source catalog belongs to the meta commissioner (superuser)."""
from django.contrib import admin

from .models import (Coach, Conference, ConferenceMembership, HittingGameLog,
                     PitchingGameLog, Player, PlayerProfile, RealGame, RealTeam, ScheduledGame)


class SourceCatalogAdmin(admin.ModelAdmin):
    """Model permissions and league commissioner status cannot grant source access."""

    def _is_meta_commissioner(self, request):
        return bool(request.user.is_active and request.user.is_staff
                    and request.user.is_superuser)

    def has_module_permission(self, request):
        return self._is_meta_commissioner(request)

    def has_view_permission(self, request, obj=None):
        return self._is_meta_commissioner(request)

    def has_add_permission(self, request):
        return self._is_meta_commissioner(request)

    def has_change_permission(self, request, obj=None):
        return self._is_meta_commissioner(request)

    def has_delete_permission(self, request, obj=None):
        return self._is_meta_commissioner(request)


@admin.register(Conference)
class ConferenceAdmin(SourceCatalogAdmin):
    list_display = ['name', 'slug', 'website_url']
    search_fields = ['name', 'slug']


@admin.register(RealTeam)
class RealTeamAdmin(SourceCatalogAdmin):
    list_display = ['name', 'abbreviation', 'sport', 'roster_url']
    list_filter = ['sport']
    search_fields = ['name', 'abbreviation']


@admin.register(ConferenceMembership)
class ConferenceMembershipAdmin(SourceCatalogAdmin):
    list_display = ['team', 'conference', 'season', 'sport', 'source_url']
    list_filter = ['season', 'sport', 'conference']


@admin.register(Player)
class PlayerAdmin(SourceCatalogAdmin):
    list_display = ['first_name', 'last_name', 'real_team', 'season', 'position']
    list_filter = ['season', 'real_team__sport']
    search_fields = ['first_name', 'last_name', 'source_id']
    exclude = ['fantasy_team', 'fantasy_team_since', 'cached_season_points',
               'cached_weekly_points', 'cached_games_played', 'cached_ppg']


@admin.register(RealGame)
class RealGameAdmin(SourceCatalogAdmin):
    list_display = ['__str__', 'date', 'home_team', 'away_team', 'winner']
    list_filter = ['date']


@admin.register(PlayerProfile)
class PlayerProfileAdmin(SourceCatalogAdmin):
    list_display = ['player', 'height_inches', 'weight_lbs', 'hometown', 'retrieved_at']
    list_filter = ['player__season', 'player__real_team__sport']
    search_fields = ['player__first_name', 'player__last_name', 'hometown']
    readonly_fields = ['source_fields', 'source_sha256', 'retrieved_at']


@admin.register(HittingGameLog)
class HittingGameLogAdmin(SourceCatalogAdmin):
    exclude = ['entered_by']


@admin.register(PitchingGameLog)
class PitchingGameLogAdmin(SourceCatalogAdmin):
    exclude = ['entered_by']


@admin.register(Coach)
class CoachAdmin(SourceCatalogAdmin):
    list_display = ['display_name', 'kind', 'real_team']
    list_filter = ['kind', 'real_team__sport']
    search_fields = ['first_name', 'last_name', 'real_team__name']
    exclude = ['fantasy_team', 'fantasy_team_since', 'cached_season_points',
               'cached_weekly_points']


@admin.register(ScheduledGame)
class ScheduledGameAdmin(SourceCatalogAdmin):
    list_display = ['date', 'away_team_name', 'home_team_name', 'sport', 'status']
    list_filter = ['sport', 'status', 'date']
