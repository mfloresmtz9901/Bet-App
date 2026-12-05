import os
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.core.management.base import CommandError
from django.db import connection
from django.utils import timezone

from bet_app.apps.core_data.api_football import TransientProviderError
from bet_app.apps.core_data.models import Competition
from bet_app.apps.core_data.models import CompetitionSeason

from .fixture_import import import_fixtures
from .models import FixtureImportRun

SCHEDULE_TIMEZONE = "America/Mexico_City"
# PostgreSQL session lock shared by manual and scheduled daily refreshes.
FIXTURE_LOCK_ID = 0x424554464958
LOOKBACK_DAYS = 3
LOOKAHEAD_DAYS = 7


def refresh_fixtures():
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [FIXTURE_LOCK_ID])
        if not cursor.fetchone()[0]:
            return None
        try:
            return record_refresh()
        finally:
            cursor.execute("SELECT pg_advisory_unlock(%s)", [FIXTURE_LOCK_ID])


def record_refresh():
    today = timezone.localdate(timezone=ZoneInfo(SCHEDULE_TIMEZONE))
    run = FixtureImportRun.objects.create(
        date_from=today - timedelta(days=LOOKBACK_DAYS),
        date_to=today + timedelta(days=LOOKAHEAD_DAYS),
    )
    try:
        refresh_current_seasons(run)
    except Exception as exc:
        run.results.append(
            {
                "outcome": "failed",
                "issues": [
                    str(exc) if isinstance(exc, CommandError) else type(exc).__name__
                ],
                "failed_at": timezone.now().isoformat(),
            }
        )
        raise
    finally:
        outcomes = {result["outcome"] for result in run.results}
        if "partial" in outcomes or outcomes == {"failed", "succeeded"}:
            run.status = FixtureImportRun.Status.PARTIAL
        elif "failed" in outcomes:
            run.status = FixtureImportRun.Status.FAILED
        else:
            run.status = FixtureImportRun.Status.SUCCEEDED
        run.finished_at = timezone.now()
        run.save(update_fields=["status", "finished_at", "results"])
    return run


def refresh_current_seasons(run):
    api_key = os.environ.get("API_FOOTBALL_KEY", "").strip()
    if not api_key:
        msg = "Set API_FOOTBALL_KEY before refreshing football fixtures."
        raise CommandError(msg)

    competitions = Competition.objects.enabled_for_import()
    seasons = (
        CompetitionSeason.objects.filter(competition__in=competitions, current=True)
        .select_related("competition")
        .order_by("competition__remote_id", "year")
    )
    for season in seasons:
        result = {"league_id": season.competition.remote_id, "season": season.year}
        try:
            count, issues = import_fixtures(api_key, season, run.date_from, run.date_to)
        except CommandError as exc:
            run.results.append(
                {
                    **result,
                    "outcome": "failed",
                    "issues": [str(exc)],
                    "retryable": isinstance(exc, TransientProviderError),
                    "failed_at": timezone.now().isoformat(),
                }
            )
            continue

        result.update(outcome="succeeded", fixtures=count)
        if issues:
            result.update(
                outcome="partial" if count else "failed",
                issues=issues,
                failed_at=timezone.now().isoformat(),
            )
        run.results.append(result)
