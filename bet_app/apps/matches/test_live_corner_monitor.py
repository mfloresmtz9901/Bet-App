from datetime import UTC
from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from unittest.mock import Mock

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse
from django.utils import timezone
from django_celery_beat.models import PeriodicTask

from bet_app.apps.core_data.models import Competition
from bet_app.apps.core_data.models import Country
from bet_app.apps.core_data.models import Team
from bet_app.apps.matches.corner_forecast import probability_of_at_least
from bet_app.apps.matches.live_match_monitor import save_sample
from bet_app.apps.matches.management.commands.monitor_football_corners import (
    PRIORITY_SCHEDULE_NAME,
)
from bet_app.apps.matches.management.commands.monitor_football_corners import (
    SCHEDULE_NAME,
)
from bet_app.apps.matches.matchday_analysis import record_matchday_analysis
from bet_app.apps.matches.models import CornerAlert
from bet_app.apps.matches.models import LiveMatchSample
from bet_app.apps.matches.models import Match
from bet_app.apps.matches.models import MatchAnalysisSnapshot
from bet_app.apps.matches.tasks import monitor_corner_alerts


@pytest.mark.django_db
def test_live_monitor_captures_inputs_and_alerts_once(monkeypatch, admin_client):
    kickoff = datetime(2026, 12, 5, 20, tzinfo=UTC)
    now = kickoff - timedelta(hours=1)
    monkeypatch.setattr(timezone, "now", lambda: now)
    monkeypatch.setenv("API_FOOTBALL_KEY", "test-key")
    match = create_fixture_with_history(kickoff)
    home, away = match.home_team, match.away_team
    later_minute = 70
    minute = 60
    now = kickoff + timedelta(minutes=minute)
    player_statistics = [{"players": [{"player": {"id": 123}, "statistics": []}]}]
    team_statistics = [
        {
            "team": {"id": team.remote_id},
            "statistics": [
                {"type": "Corner Kicks", "value": 4},
                {"type": "Fouls", "value": 8},
            ],
        }
        for team in (home, away)
    ]
    events = [{"type": "subst", "time": {"elapsed": 55}}]
    lineups = [{"team": {"id": home.remote_id}, "startXI": []}]
    calls = []

    def fetch(api_key, endpoint, **filters):
        calls.append(endpoint)
        assert api_key == "test-key"
        if endpoint == "fixtures":
            assert filters == {"live": "140"}
            return [
                {
                    "fixture": {
                        "id": match.remote_id,
                        "status": {"short": "2H", "elapsed": minute},
                    },
                    "league": {"round": "Regular Season - 15"},
                    "goals": {"home": 0, "away": 1},
                    "events": events,
                }
            ]
        assert filters == {"fixture": match.remote_id}
        if endpoint == "fixtures/players" and minute == later_minute:
            msg = "Player feed temporarily unavailable."
            raise CommandError(msg)
        return {
            "fixtures/statistics": team_statistics,
            "fixtures/players": player_statistics,
            "fixtures/lineups": lineups,
        }[endpoint]

    monkeypatch.setattr("bet_app.apps.matches.live_match_monitor.fetch", fetch)
    call_command("monitor_football_corners")
    sample = LiveMatchSample.objects.get(match=match)
    alert = CornerAlert.objects.get(match=match)
    assert (alert.side, alert.threshold, alert.sample_id) == ("home", 5, sample.pk)
    assert sample.elapsed_minute == minute
    assert sample.rivalry_label == "Local derby"
    assert sample.fixture["events"] == events
    assert sample.fixture["lineups"] == lineups
    assert sample.team_statistics == team_statistics
    assert sample.player_statistics == player_statistics
    assert sample.forecasts["home"]["probability"] == pytest.approx(0.864665)
    assert sample.forecasts["away"]["probability"] == alert.probability
    assert [item["corners"] for item in sample.forecasts["home"]["recent_results"]] == [
        3,
        6,
    ]

    minute = later_minute
    now = kickoff + timedelta(minutes=minute)
    call_command("monitor_football_corners")
    latest = match.live_samples.first()
    assert latest.player_statistics == []
    assert latest.forecasts["home"]["window_corners"] == 0
    assert latest.forecasts["home"]["window_minutes"] == minute - sample.elapsed_minute
    assert list(CornerAlert.objects.filter(match=match)) == [alert]
    assert calls.count("fixtures/lineups") == 1

    assert_admin_records(admin_client, alert, sample)


def create_fixture_with_history(kickoff):
    country = Country.objects.create(code="ES", name="Spain", deactivate=False)
    competition = Competition.objects.create(
        remote_id=140, name="La Liga", country=country, active=True
    )
    season = competition.seasons.create(year=2026)
    home = Team.objects.create(remote_id=10, name="Home")
    away = Team.objects.create(remote_id=20, name="Away")
    teams = {"season": season, "home_team": home, "away_team": away}
    for days, corners in [(2, 6), (1, 3)]:
        earlier = Match.objects.create(
            remote_id=100 + days,
            kickoff=kickoff - timedelta(days=days),
            status=Match.Status.FINISHED,
            **teams,
        )
        earlier.statistics.create(side="home", corners=corners, is_final=True)
        earlier.statistics.create(side="away", corners=6, is_final=True)

    match = Match.objects.create(
        remote_id=103, kickoff=kickoff, rivalry_label="Local derby", **teams
    )
    match.analysis_snapshots.create(
        kind=MatchAnalysisSnapshot.Kind.PREDICTION,
        match_status=Match.Status.SCHEDULED,
        home_expected_corners=6,
        away_expected_corners=6,
    )
    return match


def assert_admin_records(admin_client, alert, sample):
    for model_name, record in [("corneralert", alert), ("livematchsample", sample)]:
        detail = admin_client.get(
            reverse(f"admin:matches_{model_name}_change", args=[record.pk])
        )
        assert detail.status_code == HTTPStatus.OK
        displayed = detail.context["original"]
        assert (displayed.pk, displayed.match_id) == (record.pk, sample.match_id)
        if model_name == "corneralert":
            assert displayed.sample_id == sample.pk
            assert displayed.probability == alert.probability
        else:
            assert displayed.team_statistics == sample.team_statistics


def test_corner_probability_boundaries():
    assert probability_of_at_least(0, 0) == 1
    assert probability_of_at_least(1, 0) == 0
    assert probability_of_at_least(3, 3) == pytest.approx(0.57681, abs=0.00001)


@pytest.mark.django_db
def test_corner_schedule_installs_once():
    call_command("monitor_football_corners", "--install-schedule")
    call_command("monitor_football_corners", "--install-schedule")
    schedule = PeriodicTask.objects.get(name=SCHEDULE_NAME)
    assert schedule.enabled
    assert schedule.crontab.minute == "*/2"
    assert schedule.task == "bet_app.apps.matches.tasks.monitor_corner_alerts"
    priority = PeriodicTask.objects.get(name=PRIORITY_SCHEDULE_NAME)
    assert priority.enabled
    assert set(priority.crontab.schedule.minute) == set(range(60)) - set(
        range(0, 60, 2)
    )


@pytest.mark.django_db
def test_priority_poll_targets_only_latest_qualifying_fixtures(monkeypatch):
    now = datetime(2026, 12, 5, 21, tzinfo=UTC)
    monkeypatch.setattr(timezone, "now", lambda: now)
    monkeypatch.setenv("API_FOOTBALL_KEY", "test-key")
    high = create_fixture_with_history(now - timedelta(hours=1))
    other = Match.objects.create(
        remote_id=high.remote_id + 1,
        kickoff=high.kickoff,
        season=high.season,
        home_team=high.home_team,
        away_team=high.away_team,
    )
    hot = {
        "corners": 4,
        "probability": 0.8,
        "recent_results": [{"corners": 3}, {"corners": 6}],
    }
    for match, forecast in [
        (high, hot),
        (other, hot),
        (other, {**hot, "probability": 0.50}),
    ]:
        match.live_samples.create(fixture={}, forecasts={"home": forecast})
    fetch = Mock(
        return_value=[
            {
                "fixture": {
                    "id": high.remote_id,
                    "status": {"short": "FT", "elapsed": 90},
                },
                "statistics": [],
                "players": [],
                "events": [],
                "lineups": [{"team": {}}],
            }
        ]
    )
    monkeypatch.setattr("bet_app.apps.matches.live_match_monitor.fetch", fetch)

    assert monitor_corner_alerts.run(priority_only=True)["samples"] == 1
    fetch.assert_called_once_with("test-key", "fixtures", ids=str(high.remote_id))
    assert high.live_samples.first().forecasts == {}
    assert monitor_corner_alerts.run(priority_only=True)["samples"] == 0
    assert fetch.call_count == 1


@pytest.mark.django_db
@pytest.mark.parametrize("continental", [False, True])
def test_regulation_baseline_is_frozen_and_keeps_v2_in_shadow(monkeypatch, continental):
    kickoff = datetime(2026, 12, 5, 20, tzinfo=UTC)
    now = kickoff - timedelta(hours=1)
    monkeypatch.setattr(timezone, "now", lambda: now)
    match = create_fixture_with_history(kickoff)
    competition = match.season.competition
    competition.type = Competition.Format.LEAGUE
    competition.save(update_fields=["type"])
    history = Match.objects.filter(season=match.season, status=Match.Status.FINISHED)
    history.update(provider_status="FT")
    older = Match.objects.create(
        remote_id=200,
        kickoff=kickoff - timedelta(days=20),
        season=match.season,
        home_team=match.home_team,
        away_team=match.away_team,
        status=Match.Status.FINISHED,
        provider_status="FT",
    )
    older.statistics.create(side="home", corners=0, is_final=True)
    for fixture_id, provider_status in [(201, "AET"), (202, ""), (203, "PEN")]:
        extra = Match.objects.create(
            remote_id=fixture_id,
            kickoff=kickoff - timedelta(days=3),
            season=match.season,
            home_team=match.home_team,
            away_team=match.away_team,
            status=Match.Status.FINISHED,
            provider_status=provider_status,
        )
        extra.statistics.create(side="home", corners=20, is_final=True)

    if continental:
        cup = Competition.objects.create(
            remote_id=2,
            name="UEFA Champions League",
            type=Competition.Format.CUP,
            active=True,
        )
        match.season = cup.seasons.create(year=2026)
        match.save(update_fields=["season"])
        historic_cup = Match.objects.create(
            remote_id=204,
            kickoff=kickoff - timedelta(days=2),
            season=match.season,
            home_team=match.home_team,
            away_team=match.away_team,
            status=Match.Status.FINISHED,
            provider_status="FT",
        )
        historic_cup.statistics.create(side="home", corners=20, is_final=True)

    record_matchday_analysis(now, predictions_only=True)
    record_matchday_analysis(now, predictions_only=True)
    prediction = match.analysis_snapshots.get(
        kind=MatchAnalysisSnapshot.Kind.PREDICTION_V2
    )
    expected_average = 3
    assert prediction.home_expected_corners == expected_average
    assert prediction.baseline_evidence["home"]["fixture_ids"] == [
        101,
        102,
        older.remote_id,
    ]
    assert prediction.baseline_evidence["away"]["method"] == "recent_dates"

    now = kickoff + timedelta(minutes=60)
    statistics = [
        {
            "team": {"id": match.home_team.remote_id},
            "statistics": [{"type": "Corner Kicks", "value": 4}],
        },
    ]
    fixture = {"fixture": {"status": {"short": "2H", "elapsed": 60}}}
    save_sample(match, fixture, statistics, [])
    sample = match.live_samples.get()
    assert sample.forecasts["home"]["version"] == "corner-pace-v1"
    assert sample.shadow_forecasts["home"]["version"] == "corner-pace-v2"
    assert (
        sample.shadow_forecasts["home"]["probability"]
        < sample.forecasts["home"]["probability"]
    )
    assert (
        CornerAlert.objects.get(match=match).probability
        == sample.forecasts["home"]["probability"]
    )
