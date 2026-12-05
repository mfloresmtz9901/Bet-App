from celery import shared_task
from django.core.management.base import CommandError
from django.db import connection
from django.utils import timezone

from .fixture_refresh import refresh_fixtures
from .kickoff_alerts import create_kickoff_alerts
from .live_match_monitor import monitor_live_corners
from .matchday_analysis import record_matchday_analysis
from .models import FixtureImportRun

CORNER_MONITOR_LOCK_ID = 0x424554434F52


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
def monitor_corner_alerts(*, priority_only=False):
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [CORNER_MONITOR_LOCK_ID])
        if not cursor.fetchone()[0]:
            return {"status": "already running"}
        try:
            if not priority_only:
                record_matchday_analysis(timezone.now(), predictions_only=True)
            return monitor_live_corners(priority_only=priority_only)
        finally:
            cursor.execute("SELECT pg_advisory_unlock(%s)", [CORNER_MONITOR_LOCK_ID])
