from django.contrib import admin

from .models import Competition
from .models import CompetitionSeason
from .models import Country
from .models import FootballCatalogRun
from .models import Participation
from .models import Team
from .models import Venue


@admin.register(Country)
class CountryAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "deactivate")
    list_filter = ("deactivate",)
    search_fields = ("name", "code")


@admin.register(Competition)
class CompetitionAdmin(admin.ModelAdmin):
    list_display = ("name", "country", "type", "active", "deactivate")
    list_filter = ("country", "type", "active", "deactivate")
    search_fields = ("name", "remote_id")


@admin.register(CompetitionSeason)
class CompetitionSeasonAdmin(admin.ModelAdmin):
    list_display = ("competition", "year", "current", "fixture_statistics_available")
    list_filter = ("year", "current", "fixture_statistics_available")
    search_fields = ("competition__name",)


class TeamParticipationInline(admin.TabularInline):
    model = Participation
    fields = ("season", "active")
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Team)
class TeamAdmin(admin.ModelAdmin):
    list_display = ("name", "remote_id", "code", "country", "team_type", "venue")
    list_filter = ("country", "team_type")
    list_select_related = ("country", "venue")
    search_fields = ("name", "code", "=remote_id")
    readonly_fields = ("remote_id",)
    inlines = (TeamParticipationInline,)

    def has_add_permission(self, request):
        return False


@admin.register(Venue)
class VenueAdmin(admin.ModelAdmin):
    list_display = ("name", "remote_id", "city", "capacity")
    search_fields = ("name", "city", "=remote_id")


@admin.register(FootballCatalogRun)
class FootballCatalogRunAdmin(admin.ModelAdmin):
    list_display = ("id", "status", "started_at", "finished_at")
    list_filter = ("status",)
    ordering = ("-started_at",)
    readonly_fields = ("status", "started_at", "finished_at", "results")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
