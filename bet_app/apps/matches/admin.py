from zoneinfo import ZoneInfo

from django.contrib import admin
from django.utils import timezone

from .fixture_refresh import SCHEDULE_TIMEZONE
from .models import CornerAlert
from .models import FixtureImportRun
from .models import KickoffAlert
from .models import LiveCornerMarketSnapshot
from .models import LiveMatchSample
from .models import Match
from .models import MatchAnalysisSnapshot
from .models import MatchTeamStatistics
from .models import TelegramCornerDelivery
from .models import TelegramYellowCardDelivery
from .models import YellowCardAlert
from .models import YellowCardForecast


class MatchTeamStatisticsInline(admin.TabularInline):
    model = MatchTeamStatistics
    fields = (
        "side",
        "corners",
        "yellow_cards",
        "shots_on_target",
        "is_final",
        "updated_at",
    )
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Match)
class MatchAdmin(admin.ModelAdmin):
    inlines = (MatchTeamStatisticsInline,)
    list_display = (
        "remote_id",
        "season",
        "kickoff",
        "home_team",
        "away_team",
        "status",
        "provider_status",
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
        "provider_status",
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


@admin.register(MatchAnalysisSnapshot)
class MatchAnalysisSnapshotAdmin(admin.ModelAdmin):
    list_display = (
        "match",
        "kind",
        "captured_at",
        "match_status",
        "home_expected_corners",
        "away_expected_corners",
        "home_corners",
        "away_corners",
    )
    readonly_fields = (*list_display, "baseline_evidence")
    list_filter = ("kind", "match_status")
    list_select_related = ("match__home_team", "match__away_team")
    search_fields = (
        "=match__remote_id",
        "match__home_team__name",
        "match__away_team__name",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(LiveMatchSample)
class LiveMatchSampleAdmin(admin.ModelAdmin):
    list_display = (
        "match",
        "elapsed_minute",
        "v1_chances",
        "v2_chances",
        "captured_at",
    )
    readonly_fields = (
        *list_display,
        "rivalry_label",
        "fixture",
        "team_statistics",
        "player_statistics",
        "forecasts",
        "shadow_forecasts",
    )
    list_select_related = ("match__home_team", "match__away_team")
    search_fields = ("=match__remote_id",)

    @admin.display(description="v1 home / away")
    def v1_chances(self, sample):
        return self.corner_chances(sample.forecasts)

    @admin.display(description="v2 home / away")
    def v2_chances(self, sample):
        return self.corner_chances(sample.shadow_forecasts)

    def corner_chances(self, forecasts):
        return " / ".join(
            f"{forecasts[side]['probability']:.0%}" if side in forecasts else "—"
            for side in MatchTeamStatistics.Side.values
        )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CornerAlert)
class CornerAlertAdmin(admin.ModelAdmin):
    list_display = ("match", "version", "side", "threshold", "chance", "created_at")
    readonly_fields = (*list_display, "sample", "recent_corner_totals")
    list_filter = ("version",)
    list_select_related = ("match__home_team", "match__away_team", "sample")
    search_fields = ("=match__remote_id",)

    @admin.display(description="Estimated chance", ordering="probability")
    def chance(self, alert):
        return f"{alert.probability:.0%}"

    @admin.display(description="Recent corner totals (newest first)")
    def recent_corner_totals(self, alert):
        if alert.version == CornerAlert.Version.V3:
            return "—"
        recent = alert.sample.forecasts[alert.side]["recent_results"]
        return ", ".join(str(item["corners"]) for item in recent)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(LiveCornerMarketSnapshot)
class LiveCornerMarketSnapshotAdmin(admin.ModelAdmin):
    list_display = ("sample", "quote_status", "selected_market", "checked_at")
    readonly_fields = (
        *list_display,
        "provider_updated_at",
        "provider_minute",
        "quotes",
        "offset_forecasts",
        "candidate",
    )
    list_filter = ("quote_status",)
    list_select_related = ("sample__match__home_team", "sample__match__away_team")
    search_fields = ("=sample__match__remote_id",)
    ordering = ("-checked_at",)

    @admin.display(description="v3 shadow candidate")
    def selected_market(self, snapshot):
        candidate = snapshot.candidate
        if candidate:
            return (
                f"{candidate['scope'].title()} over {candidate['line']} "
                f"({candidate['probability']:.0%})"
            )
        return "—"

    def has_add_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(TelegramCornerDelivery, TelegramYellowCardDelivery)
class TelegramDeliveryAdmin(admin.ModelAdmin):
    list_display = ("alert", "status", "message_id", "attempted_at")
    readonly_fields = (*list_display, "chat_id", "error")
    list_filter = ("status",)
    list_select_related = ("alert__match__home_team", "alert__match__away_team")
    ordering = ("-attempted_at",)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(YellowCardForecast)
class YellowCardForecastAdmin(admin.ModelAdmin):
    list_display = (
        "sample",
        "version",
        "current_cards",
        "burst_cards",
        "probabilities",
    )
    readonly_fields = (
        *list_display,
        "quiet_minute",
        "quiet_cards",
        "burst_start_minute",
        "league_expected_total",
        "baseline_fixture_ids",
        "expected_remaining",
    )
    list_select_related = ("sample__match__home_team", "sample__match__away_team")
    search_fields = ("=sample__match__remote_id",)
    ordering = ("-sample__captured_at",)

    def has_add_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(YellowCardAlert)
class YellowCardAlertAdmin(admin.ModelAdmin):
    list_display = ("match", "target", "estimated_chance", "created_at")
    readonly_fields = (*list_display, "forecast")
    list_select_related = ("match__home_team", "match__away_team", "forecast")
    search_fields = ("=match__remote_id",)
    ordering = ("-created_at",)

    @admin.display(description="Estimated chance")
    def estimated_chance(self, alert):
        return f"{alert.probability:.0%}"

    def has_add_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
