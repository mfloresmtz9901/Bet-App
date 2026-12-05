import json
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from http import HTTPStatus

import pytest
from django.core.management import call_command
from django.urls import reverse
from django_celery_beat.models import PeriodicTask

from bet_app.apps.core_data.models import Competition
from bet_app.apps.core_data.models import Country
from bet_app.apps.core_data.models import Team
from bet_app.apps.matches.models import KickoffAlert
from bet_app.apps.matches.models import Match
from bet_app.apps.matches.tasks import monitor_kickoffs

LEAGUE_ID = 140


@pytest.fixture
def competition(db):
    country = Country.objects.create(code="ES", name="Spain", deactivate=False)
    return Competition.objects.create(
        remote_id=LEAGUE_ID,
        name="La Liga",
        country=country,
        active=True,
    )


def test_kickoff_alert_only_creates_one_record_for_eligible_fixture(
    competition,
    monkeypatch,
    admin_client,
):
    now = datetime(2026, 12, 5, 20, tzinfo=UTC)
    monkeypatch.setattr("bet_app.apps.matches.kickoff_alerts.timezone.now", lambda: now)
    season = competition.seasons.create(year=2026, current=True)
    home = Team.objects.create(remote_id=1, name="Home")
    away = Team.objects.create(remote_id=2, name="Away")
    kickoff = now + timedelta(minutes=30)
    eligible = Match.objects.create(
        remote_id=1,
        season=season,
        home_team=home,
        away_team=away,
        kickoff=kickoff,
    )
    Match.objects.bulk_create(
        [
            Match(
                remote_id=2,
                season=season,
                home_team=home,
                away_team=away,
                kickoff=kickoff,
                status=Match.Status.POSTPONED,
            ),
            Match(
                remote_id=3, season=season, home_team=home, away_team=away, kickoff=now
            ),
            Match(
                remote_id=4,
                season=season,
                home_team=home,
                away_team=away,
                kickoff=kickoff + timedelta(seconds=1),
            ),
        ]
    )

    assert monitor_kickoffs.run(LEAGUE_ID + 1) == 0
    assert monitor_kickoffs.run(LEAGUE_ID) == 1
    assert monitor_kickoffs.run(LEAGUE_ID) == 0
    alert = KickoffAlert.objects.get()
    assert alert.match == eligible
    assert alert.kickoff == kickoff
    assert alert.created_at == now

    detail = admin_client.get(
        reverse("admin:matches_kickoffalert_change", args=[alert.pk])
    )
    assert detail.status_code == HTTPStatus.OK
    assert detail.context["original"].match == eligible
    assert detail.context["original"].kickoff == kickoff
    assert "2026-12-05 14:30" in detail.content.decode()


def test_all_active_monitor_includes_newly_enabled_leagues(competition):
    home = Team.objects.create(remote_id=1, name="Home")
    away = Team.objects.create(remote_id=2, name="Away")
    other_league = Competition.objects.create(
        remote_id=LEAGUE_ID + 1,
        name="Second league",
        country=competition.country,
    )
    kickoff = datetime.now(tz=UTC) + timedelta(minutes=15)
    for league in (competition, other_league):
        Match.objects.create(
            remote_id=league.remote_id,
            season=league.seasons.create(year=2026),
            home_team=home,
            away_team=away,
            kickoff=kickoff,
        )

    assert monitor_kickoffs.run() == 1
    assert KickoffAlert.objects.get().match.remote_id == competition.remote_id
    other_league.active = True
    other_league.save(update_fields=["active"])

    assert monitor_kickoffs.run() == 1
    assert monitor_kickoffs.run() == 0
    assert set(KickoffAlert.objects.values_list("match__remote_id", flat=True)) == {
        competition.remote_id,
        other_league.remote_id,
    }


def test_kickoff_monitor_schedule_is_idempotent(competition):
    call_command("monitor_football_kickoffs", str(LEAGUE_ID), "--install-schedule")
    call_command("monitor_football_kickoffs", str(LEAGUE_ID), "--install-schedule")
    task = PeriodicTask.objects.get(name="Football kickoff alert pilot")
    assert task.enabled
    assert task.task == monitor_kickoffs.name
    assert json.loads(task.kwargs) == {"league_id": LEAGUE_ID}
    assert task.crontab.minute == "*/5"
    assert str(task.crontab.timezone) == "America/Mexico_City"
    call_command("monitor_football_kickoffs", "--all-active", "--install-schedule")
    assert PeriodicTask.objects.get(name=task.name).pk == task.pk
    task.refresh_from_db()
    assert json.loads(task.kwargs) == {}
