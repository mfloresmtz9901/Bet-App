import json
from datetime import UTC
from datetime import date
from datetime import datetime
from http import HTTPStatus
from io import BytesIO
from unittest.mock import Mock

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse

from bet_app.apps.core_data.models import Competition
from bet_app.apps.core_data.models import Country
from bet_app.apps.core_data.models import Team
from bet_app.apps.matches.models import Match
from bet_app.apps.matches.models import MatchTeamStatistics


@pytest.mark.django_db
def test_statistics_import_updates_by_provider_team_id(monkeypatch, admin_client):
    monkeypatch.setenv("API_FOOTBALL_KEY", "test-key")
    competition = Competition.objects.create(remote_id=140, name="La Liga")
    season = competition.seasons.create(year=2026)
    home = Team.objects.create(remote_id=10, name="Home")
    away = Team.objects.create(remote_id=20, name="Away")
    match = Match.objects.create(
        remote_id=100,
        season=season,
        home_team=home,
        away_team=away,
    )
    first = [
        {
            "team": {"id": away.remote_id},
            "statistics": [{"type": "Corner Kicks", "value": None}],
        },
        {
            "team": {"id": home.remote_id},
            "statistics": [
                {"type": "Corner Kicks", "value": 0},
                {"type": "Yellow Cards", "value": 1},
                {"type": "Shots on Goal", "value": 2},
            ],
        },
    ]
    update = [
        {
            "team": {"id": home.remote_id},
            "statistics": [{"type": "Corner Kicks", "value": 3}],
        }
    ]
    invalid = [*first, {"team": {"id": 999}, "statistics": []}]
    responses = [
        BytesIO(json.dumps({"response": payload}).encode())
        for payload in (first, update, [], invalid)
    ]
    for response in responses:
        response.status = HTTPStatus.OK
    request_api = Mock(side_effect=responses)
    monkeypatch.setattr("bet_app.apps.core_data.api_football.urlopen", request_api)

    call_command("sync_football_statistics", str(match.remote_id))
    home_stats = match.statistics.get(side=MatchTeamStatistics.Side.HOME)
    away_stats = match.statistics.get(side=MatchTeamStatistics.Side.AWAY)
    assert (
        home_stats.corners,
        home_stats.yellow_cards,
        home_stats.shots_on_target,
    ) == (0, 1, 2)
    assert away_stats.corners is None

    call_command("sync_football_statistics", str(match.remote_id))
    call_command("sync_football_statistics", str(match.remote_id))
    with pytest.raises(CommandError, match="outside the fixture"):
        call_command("sync_football_statistics", str(match.remote_id))

    home_stats.refresh_from_db()
    away_stats.refresh_from_db()
    assert match.statistics.count() == len(first)
    assert home_stats.corners == update[0]["statistics"][0]["value"]
    assert home_stats.yellow_cards is None
    assert away_stats.corners is None
    request = request_api.call_args.args[0]
    assert request.full_url.endswith(f"/fixtures/statistics?fixture={match.remote_id}")
    assert request.get_header("X-apisports-key") == "test-key"

    detail = admin_client.get(reverse("admin:matches_match_change", args=[match.pk]))
    assert detail.status_code == HTTPStatus.OK
    displayed = detail.context["inline_admin_formsets"][0].formset.get_queryset()
    assert set(displayed.values_list("pk", "corners")) == {
        (home_stats.pk, home_stats.corners),
        (away_stats.pk, away_stats.corners),
    }


@pytest.mark.django_db
def test_collection_refreshes_live_and_previously_sampled_finals(monkeypatch):

    monkeypatch.setenv("API_FOOTBALL_KEY", "test-key")
    module = "bet_app.apps.matches.management.commands.collect_football_statistics"
    day = date(2026, 12, 5)
    monkeypatch.setattr(f"{module}.timezone.localdate", lambda **kwargs: day)
    country = Country.objects.create(code="ES", name="Spain", deactivate=False)
    competition = Competition.objects.create(
        remote_id=140,
        name="La Liga",
        country=country,
        active=True,
    )
    season = competition.seasons.create(year=2026, current=True)
    home = Team.objects.create(remote_id=10, name="Home")
    away = Team.objects.create(remote_id=20, name="Away")
    live, finished, done, historical, first_day, _outside = [
        Match.objects.create(
            remote_id=fixture_id,
            season=season,
            home_team=home,
            away_team=away,
            kickoff=kickoff,
            status=status,
        )
        for fixture_id, kickoff, status in (
            (100, datetime(2026, 12, 5, 21, tzinfo=UTC), Match.Status.LIVE),
            (101, datetime(2026, 12, 5, 21, tzinfo=UTC), Match.Status.FINISHED),
            (102, datetime(2026, 12, 5, 21, tzinfo=UTC), Match.Status.FINISHED),
            (103, datetime(2026, 12, 5, 5, 59, tzinfo=UTC), Match.Status.FINISHED),
            (104, datetime(2026, 11, 20, 6, tzinfo=UTC), Match.Status.FINISHED),
            (105, datetime(2026, 11, 20, 5, 59, tzinfo=UTC), Match.Status.FINISHED),
        )
    ]
    for match in (finished, done):
        for side in MatchTeamStatistics.Side.values:
            match.statistics.create(side=side, corners=0, is_final=match == done)
    refresh = Mock(return_value=(0, []))
    collect = Mock(return_value={})
    monkeypatch.setattr(f"{module}.import_fixtures", refresh)
    monkeypatch.setattr(f"{module}.import_statistics", collect)

    call_command("collect_football_statistics", "--today", "--limit", "1")
    collect.assert_called_once_with("test-key", live)
    assert refresh.call_args.args == ("test-key", season, day, day)
    assert refresh.call_args.kwargs == {"fixture_timezone": "America/Mexico_City"}

    collect.reset_mock()
    call_command("collect_football_statistics", "--today")
    assert [call.args[1] for call in collect.call_args_list] == [live, finished]

    collect.reset_mock()
    call_command("collect_football_statistics")
    assert refresh.call_args.args == (
        "test-key",
        season,
        date(2026, 11, 20),
        date(2026, 12, 4),
    )
    assert [call.args[1] for call in collect.call_args_list] == [historical, first_day]
