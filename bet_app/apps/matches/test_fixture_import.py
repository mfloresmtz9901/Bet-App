from datetime import UTC
from datetime import datetime
from http import HTTPStatus
from io import StringIO
from unittest.mock import Mock
from unittest.mock import call

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse

from bet_app.apps.core_data.models import Competition
from bet_app.apps.core_data.models import Country
from bet_app.apps.core_data.models import Team
from bet_app.apps.matches.models import Match

LEAGUE_ID = 140
SEASON_YEAR = 2026
HOME_ID = 1
AWAY_ID = 2
MISSING_ID = 3
FIXTURE_ID = 100
ARGS = ("140", "--season", "2026", "--from", "2026-12-01", "--to", "2026-12-08")


@pytest.fixture
def season(db):
    country = Country.objects.create(code="ES", name="Spain", deactivate=False)
    competition = Competition.objects.create(
        remote_id=LEAGUE_ID,
        name="La Liga",
        active=True,
        country=country,
    )
    season = competition.seasons.create(year=SEASON_YEAR)
    home = Team.objects.create(remote_id=HOME_ID, name="Home")
    season.participations.create(team=home)
    return season


def fixture_payload(fixture_id, status, timestamp, *, away_id=AWAY_ID, goals=None):
    return {
        "fixture": {
            "id": fixture_id,
            "status": {"short": status},
            "timestamp": timestamp,
        },
        "league": {"id": LEAGUE_ID, "season": SEASON_YEAR},
        "teams": {"home": {"id": HOME_ID}, "away": {"id": away_id}},
        "goals": goals,
    }


def test_fixture_import_updates_results_and_repairs_team_links(
    season,
    monkeypatch,
    admin_client,
):
    monkeypatch.setenv("API_FOOTBALL_KEY", "test-key")
    kickoff = datetime(2026, 12, 4, 20, tzinfo=UTC)
    revised_kickoff = kickoff.replace(hour=21)
    scheduled = fixture_payload(
        FIXTURE_ID, "NS", kickoff.timestamp(), goals={"home": 0, "away": 0}
    )
    finished = fixture_payload(
        FIXTURE_ID, "PEN", revised_kickoff.timestamp(), goals={"home": 0, "away": 0}
    )
    penalties = {"home": 4, "away": 3}
    finished["score"] = {"penalty": penalties}
    unresolved = fixture_payload(
        FIXTURE_ID + 1, "NS", kickoff.timestamp(), away_id=MISSING_ID
    )
    fetch = Mock(
        side_effect=[
            [scheduled, unresolved],
            [{"team": {"id": AWAY_ID, "name": "Away"}}],
            [finished],
        ]
    )
    monkeypatch.setattr("bet_app.apps.matches.fixture_import.fetch", fetch)

    stderr = StringIO()
    with pytest.raises(CommandError, match="synced 1 fixtures"):
        call_command("sync_football_fixtures", *ARGS, stderr=stderr)
    assert f"Fixture {FIXTURE_ID + 1}" in stderr.getvalue()
    assert str(MISSING_ID) in stderr.getvalue()
    match = Match.objects.get(remote_id=FIXTURE_ID)
    assert match.season == season
    assert match.kickoff == kickoff
    assert match.status == Match.Status.SCHEDULED
    assert match.home_goals is None
    assert match.away_team.remote_id == AWAY_ID
    assert season.participations.filter(team__remote_id=AWAY_ID).exists()

    call_command("sync_football_fixtures", *ARGS)
    match.refresh_from_db()
    assert Match.objects.count() == 1
    assert match.kickoff == revised_kickoff
    assert match.status == Match.Status.FINISHED
    assert (match.home_goals, match.away_goals) == (0, 0)
    assert (match.home_penalties, match.away_penalties) == (
        penalties["home"],
        penalties["away"],
    )
    window = {"from": "2026-12-01", "to": "2026-12-08", "timezone": "UTC"}
    fixtures_request = call(
        "test-key", "fixtures", league=LEAGUE_ID, season=SEASON_YEAR, **window
    )
    assert fetch.call_args_list == [
        fixtures_request,
        call("test-key", "teams", league=LEAGUE_ID, season=SEASON_YEAR),
        fixtures_request,
    ]

    detail = admin_client.get(reverse("admin:matches_match_change", args=[match.pk]))
    assert detail.status_code == HTTPStatus.OK
    displayed = detail.context["original"]
    assert displayed.remote_id == match.remote_id
    assert displayed.home_team == match.home_team
    assert displayed.away_team == match.away_team
    assert displayed.home_goals == match.home_goals


def test_fixture_import_rejects_reversed_dates_and_disabled_league(season, monkeypatch):
    monkeypatch.setenv("API_FOOTBALL_KEY", "test-key")
    fetch = Mock()
    monkeypatch.setattr("bet_app.apps.matches.fixture_import.fetch", fetch)

    with pytest.raises(CommandError, match="on or before"):
        call_command(
            "sync_football_fixtures",
            "140",
            "--season",
            "2026",
            "--from",
            "2026-12-08",
            "--to",
            "2026-12-01",
        )
    season.competition.active = False
    season.competition.save(update_fields=["active"])
    with pytest.raises(CommandError, match="No enabled competition"):
        call_command("sync_football_fixtures", *ARGS)
    fetch.assert_not_called()
