from celery import shared_task
from django.core.management.base import CommandError

from .fixture_refresh import refresh_fixtures
from .kickoff_alerts import create_kickoff_alerts
from .models import FixtureImportRun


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
