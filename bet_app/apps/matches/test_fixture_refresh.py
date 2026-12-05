from datetime import date
from http import HTTPStatus
from unittest.mock import Mock
from unittest.mock import call

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse
from django_celery_beat.models import PeriodicTask

from bet_app.apps.core_data.api_football import TransientProviderError
from bet_app.apps.core_data.models import Competition
from bet_app.apps.core_data.models import Country
from bet_app.apps.matches.models import FixtureImportRun


@pytest.mark.django_db
def test_daily_refresh_filters_seasons_and_records_partial_failure(
    monkeypatch, admin_client
):
    monkeypatch.setenv("API_FOOTBALL_KEY", "test-key")
    monkeypatch.setattr(
        "bet_app.apps.matches.fixture_refresh.timezone.localdate",
        lambda **kwargs: date(2026, 12, 4),
    )
    country = Country.objects.create(code="ES", name="Spain", deactivate=False)
    enabled = Competition.objects.create(
        remote_id=140,
        name="La Liga",
        country=country,
        active=True,
    )
    previous = enabled.seasons.create(year=2025, current=False)
    current = enabled.seasons.create(year=2026, current=True)
    disabled = Competition.objects.create(
        remote_id=141, name="Disabled", country=country
    )
    disabled.seasons.create(year=2026, current=True)
    second = Competition.objects.create(
        remote_id=142,
        name="Second",
        country=country,
        active=True,
    )
    failed = second.seasons.create(year=2026, current=True)
    importer = Mock(side_effect=[(3, []), TransientProviderError("Timed out.")])
    monkeypatch.setattr(
        "bet_app.apps.matches.fixture_refresh.import_fixtures", importer
    )

    with pytest.raises(CommandError, match="partial"):
        call_command("refresh_football_fixtures")

    run = FixtureImportRun.objects.get()
    assert run.date_from == date(2026, 12, 1)
    assert run.date_to == date(2026, 12, 11)
    assert run.finished_at >= run.started_at
    assert run.status == FixtureImportRun.Status.PARTIAL
    assert importer.call_args_list == [
        call("test-key", current, run.date_from, run.date_to),
        call("test-key", failed, run.date_from, run.date_to),
    ]
    assert all(result["season"] != previous.year for result in run.results)
    assert run.results[-1]["retryable"]
    assert run.results[-1]["issues"] == ["Timed out."]
    detail = admin_client.get(
        reverse("admin:matches_fixtureimportrun_change", args=[run.pk]),
    )
    assert detail.status_code == HTTPStatus.OK
    assert detail.context["original"].results == run.results
    assert "Timed out." in detail.content.decode()


@pytest.mark.django_db
def test_daily_fixture_schedule_is_idempotent():
    call_command("refresh_football_fixtures", "--install-schedule")
    call_command("refresh_football_fixtures", "--install-schedule")
    task = PeriodicTask.objects.get(name="Daily football fixture refresh")
    assert task.enabled
    assert task.task == "bet_app.apps.matches.tasks.refresh_daily_fixtures"
    assert task.crontab.hour == "23"
    assert task.crontab.minute == "0"
    assert task.crontab.day_of_week == "*"
    assert str(task.crontab.timezone) == "America/Mexico_City"
