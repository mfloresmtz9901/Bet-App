from django.contrib import admin

from .models import Competition
from .models import CompetitionSeason
from .models import Country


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
