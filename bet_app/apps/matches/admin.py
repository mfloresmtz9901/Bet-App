from zoneinfo import ZoneInfo

from django.contrib import admin
from django.utils import timezone

from .fixture_refresh import SCHEDULE_TIMEZONE
from .models import FixtureImportRun
from .models import KickoffAlert
from .models import Match


@admin.register(Match)
class MatchAdmin(admin.ModelAdmin):
    list_display = (
        "remote_id",
        "season",
        "kickoff",
        "home_team",
        "away_team",
        "status",
        "home_goals",
        "away_goals",
    )
    list_filter = ("status", "season__competition")
    list_select_related = ("season__competition", "home_team", "away_team")
    search_fields = ("=remote_id", "home_team__name", "away_team__name")
    readonly_fields = (
        "remote_id",
        "season",
        "kickoff",
        "home_team",
        "away_team",
        "status",
        "home_goals",
        "away_goals",
        "home_penalties",
        "away_penalties",
        "created_at",
        "updated_at",
    )

    def has_add_permission(self, request):
        return False


@admin.register(FixtureImportRun)
class FixtureImportRunAdmin(admin.ModelAdmin):
    list_display = ("id", "status", "started_at", "finished_at", "date_from", "date_to")
    list_filter = ("status",)
    ordering = ("-started_at",)
    readonly_fields = (
        "status",
        "started_at",
        "finished_at",
        "date_from",
        "date_to",
        "results",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(KickoffAlert)
class KickoffAlertAdmin(admin.ModelAdmin):
    list_display = ("match", "kickoff_mexico_city", "current_status", "created_at")
    list_select_related = ("match__home_team", "match__away_team")
    search_fields = (
        "=match__remote_id",
        "match__home_team__name",
        "match__away_team__name",
    )
    ordering = ("-created_at",)
    readonly_fields = ("match", "kickoff_mexico_city", "current_status", "created_at")

    @admin.display(description="Kickoff at alert (Mexico City)", ordering="kickoff")
    def kickoff_mexico_city(self, alert):
        local_kickoff = timezone.localtime(alert.kickoff, ZoneInfo(SCHEDULE_TIMEZONE))
        return local_kickoff.strftime("%Y-%m-%d %H:%M")

    @admin.display(description="Current match status", ordering="match__status")
    def current_status(self, alert):
        return alert.match.get_status_display()

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
