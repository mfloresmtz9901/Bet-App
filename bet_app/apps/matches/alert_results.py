import os
from datetime import datetime
from datetime import time
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.core.management.base import CommandError
from django.db.models import Prefetch

from .fixture_refresh import SCHEDULE_TIMEZONE
from .models import CornerAlert
from .models import Match
from .models import TelegramCornerDelivery
from .models import TelegramDeliveryAttempt
from .models import TelegramYellowCardDelivery
from .models import YellowCardAlert
from .statistics_import import import_statistics
from .telegram_alerts import alert_destination


def daily_alert_report(day, *, refresh_statistics=False):
    local_zone = ZoneInfo(SCHEDULE_TIMEZONE)
    start = datetime.combine(day, time.min, tzinfo=local_zone)
    stop = datetime.combine(day + timedelta(days=1), time.min, tzinfo=local_zone)
    report = {"date": day.isoformat(), "statistics_errors": []}
    refreshed = set()
    api_key = os.environ.get("API_FOOTBALL_KEY", "").strip()
    types = (
        ("corners", CornerAlert, TelegramCornerDelivery, "TELEGRAM_CORNERS_TOPIC_ID"),
        (
            "yellow_cards",
            YellowCardAlert,
            TelegramYellowCardDelivery,
            "TELEGRAM_YELLOW_CARDS_TOPIC_ID",
        ),
    )
    for metric, model, delivery_model, variable in types:
        chat_id, _ = alert_destination(variable)
        alerts = (
            model.objects.filter(created_at__gte=start, created_at__lt=stop)
            .select_related("match__home_team", "match__away_team")
            .prefetch_related(
                Prefetch(
                    "telegram_deliveries",
                    queryset=delivery_model.objects.filter(chat_id=chat_id),
                    to_attr="destination_deliveries",
                ),
            )
        )
        summary = dict.fromkeys(
            ("generated", "delivered", "hits", "misses", "pending"), 0
        )
        for alert in alerts:
            summary["generated"] += 1
            if not any(
                entry.status == TelegramDeliveryAttempt.Status.SENT
                for entry in alert.destination_deliveries
            ):
                continue
            summary["delivered"] += 1
            match = alert.match
            total = final_total(alert, metric)
            if (
                total is None
                and refresh_statistics
                and api_key
                and match.status == Match.Status.FINISHED
                and match.provider_status == "FT"
                and match.pk not in refreshed
            ):
                refreshed.add(match.pk)
                try:
                    import_statistics(api_key, match)
                except CommandError as exc:
                    report["statistics_errors"].append(
                        f"Fixture {match.remote_id}: {exc}"
                    )
                total = final_total(alert, metric)

            target = alert.threshold if metric == "corners" else alert.target
            outcome = (
                "pending"
                if total is None
                else ("hits" if total >= target else "misses")
            )
            summary[outcome] += 1
        settled = summary["hits"] + summary["misses"]
        summary["hit_rate"] = round(summary["hits"] / settled, 4) if settled else None
        report[metric] = summary
    return report


def final_total(alert, metric):
    match = alert.match
    if match.status != Match.Status.FINISHED or match.provider_status != "FT":
        return None
    required_sides = {"home", "away"}
    if metric == "corners" and alert.side != CornerAlert.Scope.MATCH:
        required_sides = {alert.side}
    totals = {
        stats.side: getattr(stats, metric)
        for stats in match.statistics.all()
        if stats.is_final and getattr(stats, metric) is not None
    }
    if not required_sides.issubset(totals):
        return None
    return sum(totals[side] for side in required_sides)
