from celery import shared_task
from django.core.management.base import CommandError

from .football_refresh import refresh_football_catalog
from .models import FootballCatalogRun


@shared_task(bind=True, max_retries=1, soft_time_limit=900, time_limit=960)
def refresh_catalog(self):
    run = refresh_football_catalog()
    if run is None:
        return {"status": "already running"}
    if (
        any(result.get("retryable") for result in run.results)
        and not self.request.retries
    ):
        raise self.retry(countdown=300)
    if run.status in (
        FootballCatalogRun.Status.FAILED,
        FootballCatalogRun.Status.PARTIAL,
    ):
        msg = f"Football catalog run {run.pk} finished with status {run.status}."
        raise CommandError(msg)
    return {"run_id": run.pk, "status": run.status}
