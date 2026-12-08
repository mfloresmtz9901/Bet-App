import json
from datetime import date
from datetime import datetime

from celery import shared_task
from django.core.management.base import CommandError
from django.db import connection
from django.utils import timezone
from django_celery_beat.models import PeriodicTask

from .alert_results import daily_alert_report
from .fixture_refresh import refresh_fixtures
from .kickoff_alerts import create_kickoff_alerts
from .live_match_monitor import monitor_live_corners
from .matchday_analysis import record_matchday_analysis
from .models import CornerAlert
from .models import FixtureImportRun
from .telegram_alerts import deliver_corner_alerts
from .telegram_alerts import deliver_yellow_card_alerts
from .yellow_card_regimes import analyze_live_yellow_cards

CORNER_MONITOR_LOCK_ID = 0x424554434F52
CORNER_DELIVERY_SCHEDULE_NAME = "Telegram corner alert delivery"


@shared_task(bind=True, max_retries=1, soft_time_limit=900, time_limit=960)
def refresh_daily_fixtures(self):
    run = refresh_fixtures()
    if run is None:
        return {"status": "already running"}
    if (
        any(result.get("retryable") for result in run.results)
        and not self.request.retries
    ):
        raise self.retry(countdown=300)
    if run.status != FixtureImportRun.Status.SUCCEEDED:
        msg = f"Fixture import run {run.pk} finished with status {run.status}."
        raise CommandError(msg)
    return {"run_id": run.pk, "status": run.status}


@shared_task
def monitor_kickoffs(league_id=None):
    return create_kickoff_alerts(league_id)


@shared_task
def monitor_corner_alerts(
    *, priority_only=False, market_alerts=False, market_alerts_until=None
):
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [CORNER_MONITOR_LOCK_ID])
        if not cursor.fetchone()[0]:
            return {"status": "already running"}
        try:
            if not priority_only:
                record_matchday_analysis(timezone.now(), predictions_only=True)
            market_alerts_active = market_alerts and (
                market_alerts_until is None
                or timezone.now() < datetime.fromisoformat(market_alerts_until)
            )
            return monitor_live_corners(
                priority_only=priority_only,
                publish_market_alerts=market_alerts_active,
                on_market_alert=enqueue_market_corner_alert,
            )
        finally:
            cursor.execute("SELECT pg_advisory_unlock(%s)", [CORNER_MONITOR_LOCK_ID])


@shared_task
def push_telegram_corner_alerts(since, version=CornerAlert.Version.V1):
    return deliver_corner_alerts(datetime.fromisoformat(since), version=version)


def enqueue_market_corner_alert(alert_id, expires):
    push_telegram_market_corner_alert.apply_async(
        args=(alert_id,), expires=expires, retry=False
    )


@shared_task
def push_telegram_market_corner_alert(alert_id):
    schedule = PeriodicTask.objects.filter(
        name=CORNER_DELIVERY_SCHEDULE_NAME,
        task=push_telegram_corner_alerts.name,
        enabled=True,
    ).first()
    now = timezone.now()
    if (
        schedule is None
        or (schedule.start_time and now < schedule.start_time)
        or (schedule.expires and now >= schedule.expires)
    ):
        return {"status": "inactive"}
    options = json.loads(schedule.kwargs)
    if options.get("version") != CornerAlert.Version.V3:
        return {"status": "inactive"}
    return deliver_corner_alerts(
        datetime.fromisoformat(options["since"]),
        version=CornerAlert.Version.V3,
        alert_id=alert_id,
    )


@shared_task
def monitor_yellow_cards():
    return analyze_live_yellow_cards()


@shared_task
def push_telegram_yellow_card_alerts(since):
    return deliver_yellow_card_alerts(datetime.fromisoformat(since))


@shared_task
def report_daily_telegram_alerts(day):
    return daily_alert_report(date.fromisoformat(day), refresh_statistics=True)
