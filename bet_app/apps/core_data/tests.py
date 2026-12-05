from datetime import date
from http import HTTPStatus
from unittest.mock import Mock
from unittest.mock import call

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError
from django.db import transaction
from django.test import TestCase
from django.urls import reverse
from django_celery_beat.models import PeriodicTask

from bet_app.apps.core_data.api_football import TransientProviderError
from bet_app.apps.core_data.management.commands import sync_football_catalog
from bet_app.apps.core_data.models import Competition
from bet_app.apps.core_data.models import CompetitionSeason
from bet_app.apps.core_data.models import Country
from bet_app.apps.core_data.models import FootballCatalogRun
from bet_app.apps.core_data.models import Participation
from bet_app.apps.core_data.models import Team


class ParticipationTests(TestCase):
    def setUp(self):
        self.team = Team.objects.create(remote_id=1, name="Team")
        self.competition = Competition.objects.create(remote_id=1, name="Cup")
        self.season = CompetitionSeason.objects.create(
            competition=self.competition,
            year=2026,
        )

    def test_duplicate_participation_is_rejected(self):
        Participation.objects.create(season=self.season, team=self.team)
        with pytest.raises(IntegrityError), transaction.atomic():
            Participation.objects.create(season=self.season, team=self.team)

    def test_national_team_can_enter_multiple_competitions(self):
        self.team.team_type = Team.TeamType.NATIONAL
        self.team.save()
        other = Competition.objects.create(remote_id=2, name="Cup")
        other_season = CompetitionSeason.objects.create(competition=other, year=2026)
        Participation.objects.create(season=self.season, team=self.team)
        Participation.objects.create(season=other_season, team=self.team)
        assert set(self.team.participations.values_list("season_id", flat=True)) == {
            self.season.pk,
            other_season.pk,
        }

    def test_country_deletion_preserves_competition_and_participation(self):
        country = Country.objects.create(code="MX", name="Mexico")
        self.competition.country = country
        self.competition.save()
        participation = Participation.objects.create(season=self.season, team=self.team)
        country.delete()
        self.competition.refresh_from_db()
        assert self.competition.country_id is None
        assert Participation.objects.filter(pk=participation.pk).exists()

    def test_shared_team_names_and_codes_are_allowed(self):
        other = Team.objects.create(
            remote_id=2,
            name=self.team.name,
            code=self.team.code,
        )
        assert other.pk != self.team.pk


@pytest.mark.django_db
def test_catalog_sync_preserves_selection(monkeypatch):
    monkeypatch.setenv("API_FOOTBALL_KEY", "test-key")
    countries = [
        {"code": "MX", "name": "Mexico", "flag": None},
        {"code": "GB-ENG", "name": "England"},
        {"code": None, "name": "World"},
    ]
    leagues = [
        {
            "league": {"id": 262, "name": "Liga MX", "type": "League"},
            "seasons": [
                {
                    "year": 2025,
                    "current": True,
                    "coverage": {"fixtures": {"statistics_fixtures": True}},
                },
                {"year": 2024, "current": False},
            ],
        },
    ]
    fetch = Mock(side_effect=[countries, leagues, countries, leagues])
    monkeypatch.setattr(sync_football_catalog, "fetch", fetch)

    call_command("sync_football_catalog", "countries")
    mexico = Country.objects.get(code="MX")
    assert mexico.deactivate
    assert set(Country.objects.values_list("code", flat=True)) == {"MX", "GB-ENG"}
    mexico.deactivate = False
    mexico.save(update_fields=["deactivate"])

    call_command("sync_football_catalog", "leagues")
    league = Competition.objects.get(remote_id=262)
    assert league.country == mexico
    assert not Competition.objects.enabled_for_import().exists()
    league.active = True
    league.save(update_fields=["active"])

    call_command("sync_football_catalog", "countries")
    call_command("sync_football_catalog", "leagues")
    assert fetch.call_args_list == [
        call("test-key", "countries"),
        call("test-key", "leagues", code="MX"),
        call("test-key", "countries"),
        call("test-key", "leagues", code="MX"),
    ]
    assert Competition.objects.enabled_for_import().get() == league
    assert list(
        league.seasons.order_by("year").values_list(
            "year", "current", "fixture_statistics_available"
        )
    ) == [(2024, False, None), (2025, True, True)]

    league.deactivate = True
    league.save(update_fields=["deactivate"])
    assert not Competition.objects.enabled_for_import().exists()
    league.deactivate = False
    league.save(update_fields=["deactivate"])
    mexico.deactivate = True
    mexico.save(update_fields=["deactivate"])
    assert not Competition.objects.enabled_for_import().exists()


def test_catalog_models_are_accessible_in_admin(admin_client):
    country = Country.objects.create(code="MX", name="Mexico")
    url = reverse("admin:core_data_country_change", args=[country.pk])
    response = admin_client.get(url)
    assert response.status_code == HTTPStatus.OK
    assert response.context["original"] == country
    for view in (
        "admin:core_data_competition_changelist",
        "admin:core_data_competitionseason_changelist",
    ):
        assert admin_client.get(reverse(view)).status_code == HTTPStatus.OK


@pytest.mark.django_db
def test_team_sync_imports_selected_season_and_preserves_participation(
    monkeypatch,
    admin_client,
):
    monkeypatch.setenv("API_FOOTBALL_KEY", "test-key")
    country = Country.objects.create(code="MX", name="Mexico", deactivate=False)
    competition = Competition.objects.create(
        remote_id=262,
        name="Liga MX",
        country=country,
        active=True,
    )
    season = competition.seasons.create(year=2025, current=True)
    venue_id = 5
    team_data = {"id": 17, "name": "Club", "country": "Mexico", "national": False}
    fetch = Mock(
        side_effect=[
            [{"team": team_data, "venue": {"id": venue_id, "name": "Stadium"}}],
            [{"team": {**team_data, "name": "Updated Club"}, "venue": None}],
        ]
    )
    monkeypatch.setattr(
        "bet_app.apps.core_data.management.commands.sync_football_teams.fetch",
        fetch,
    )

    call_command("sync_football_teams", "262")
    participation = Participation.objects.get(season=season, team__remote_id=17)
    participation.active = True
    participation.save(update_fields=["active"])
    call_command("sync_football_teams", "262", "--season", "2025")

    assert fetch.call_args_list == [
        call("test-key", "teams", league=262, season=2025),
        call("test-key", "teams", league=262, season=2025),
    ]
    assert Team.objects.count() == Participation.objects.count() == 1
    participation.refresh_from_db()
    assert participation.active
    assert participation.team.name == "Updated Club"
    assert participation.team.country == country
    assert participation.team.venue.remote_id == venue_id

    team = participation.team
    team_list = admin_client.get(
        reverse("admin:core_data_team_changelist"),
        {"q": team.remote_id},
    )
    assert team_list.status_code == HTTPStatus.OK
    assert list(team_list.context["cl"].result_list) == [team]

    team_detail = admin_client.get(
        reverse("admin:core_data_team_change", args=[team.pk])
    )
    assert team_detail.status_code == HTTPStatus.OK
    assert team_detail.context["original"] == team
    assert str(season) in team_detail.content.decode()

    venue_detail = admin_client.get(
        reverse("admin:core_data_venue_change", args=[team.venue_id]),
    )
    assert venue_detail.status_code == HTTPStatus.OK
    assert venue_detail.context["original"] == team.venue


@pytest.mark.django_db
def test_team_sync_missing_skips_imported_and_disabled_competitions(monkeypatch):
    monkeypatch.setenv("API_FOOTBALL_KEY", "test-key")
    country = Country.objects.create(code="ES", name="Spain", deactivate=False)

    def create_season(league_id, *, active=True):
        competition = Competition.objects.create(
            remote_id=league_id,
            name=f"League {league_id}",
            country=country,
            active=active,
        )
        return competition.seasons.create(year=2025, current=True)

    imported = create_season(1)
    unavailable = create_season(2)
    pending = create_season(3)
    disabled = create_season(4, active=False)
    team = Team.objects.create(remote_id=17, name="Existing club")
    Participation.objects.create(season=imported, team=team)

    response = [{"team": {"id": team.remote_id, "name": team.name}}]
    fetch = Mock(side_effect=[[], response, response])
    monkeypatch.setattr(
        "bet_app.apps.core_data.management.commands.sync_football_teams.fetch",
        fetch,
    )

    with pytest.raises(CommandError, match=r"Imported 1, skipped 1, failed 1"):
        call_command("sync_football_teams", "--missing")

    assert pending.participations.get().team == team
    assert not unavailable.participations.exists()
    assert not disabled.participations.exists()

    call_command("sync_football_teams", "--missing", "--season", "2025")
    call_command("sync_football_teams", "--missing")
    assert unavailable.participations.get().team == team
    assert fetch.call_args_list == [
        call("test-key", "teams", league=2, season=2025),
        call("test-key", "teams", league=3, season=2025),
        call("test-key", "teams", league=2, season=2025),
    ]


@pytest.mark.django_db
def test_weekly_catalog_records_rollover_and_provider_failures(
    monkeypatch, admin_client
):
    monkeypatch.setenv("API_FOOTBALL_KEY", "test-key")
    monkeypatch.setattr(
        "bet_app.apps.core_data.football_refresh.timezone.localdate",
        lambda **kwargs: date(2026, 12, 7),
    )
    country = Country.objects.create(code="BR", name="Brazil", deactivate=False)
    league_id = 71
    competition = Competition.objects.create(
        remote_id=league_id,
        name="Série A",
        country=country,
        active=True,
    )
    next_year = 2027
    leagues = [
        {
            "league": {"id": league_id, "name": competition.name, "type": "League"},
            "seasons": [
                {"year": 2026, "current": True},
                {"year": next_year, "current": False, "start": "2027-01-27"},
                {"year": 2028, "current": False, "start": "2028-01-26"},
            ],
        }
    ]
    teams = [{"team": {"id": 17, "name": "Club", "country": country.name}}]
    fetch = Mock(
        side_effect=[
            leagues,
            TransientProviderError("Provider timeout."),
            [],
            leagues,
            teams,
            teams,
        ]
    )
    monkeypatch.setattr("bet_app.apps.core_data.football_refresh.fetch", fetch)

    with pytest.raises(CommandError, match="partial"):
        call_command("refresh_football_catalog")
    run = FootballCatalogRun.objects.latest("pk")
    assert run.finished_at >= run.started_at
    assert [result["outcome"] for result in run.results] == [
        "succeeded",
        "failed",
        "pending",
    ]
    assert run.results[1]["retryable"]
    assert "failed_at" in run.results[1]
    detail = admin_client.get(
        reverse("admin:core_data_footballcatalogrun_change", args=[run.pk]),
    )
    assert detail.status_code == HTTPStatus.OK
    assert detail.context["original"].results == run.results
    assert "Provider timeout." in detail.content.decode()

    call_command("refresh_football_catalog")
    assert (
        FootballCatalogRun.objects.latest("pk").status
        == FootballCatalogRun.Status.SUCCEEDED
    )
    assert (
        competition.seasons.get(year=next_year).participations.get().team.name == "Club"
    )
    assert (
        fetch.call_args_list
        == [
            call("test-key", "leagues", code="BR"),
            call("test-key", "teams", league=league_id, season=2026),
            call("test-key", "teams", league=league_id, season=next_year),
        ]
        * 2
    )


@pytest.mark.django_db
def test_weekly_catalog_schedule_is_idempotent():
    call_command("refresh_football_catalog", "--install-schedule")
    call_command("refresh_football_catalog", "--install-schedule")
    task = PeriodicTask.objects.get(name="Weekly football catalog refresh")
    assert task.enabled
    assert task.task == "bet_app.apps.core_data.tasks.refresh_catalog"
    assert task.crontab.hour == "21"
    assert task.crontab.minute == "0"
    assert task.crontab.day_of_week == "1"
    assert str(task.crontab.timezone) == "America/Mexico_City"


@pytest.mark.django_db
def test_uefa_catalog_opt_in_and_weekly_refresh(monkeypatch):
    monkeypatch.setenv("API_FOOTBALL_KEY", "test-key")

    def league_payload(league_id):
        return [
            {
                "league": {
                    "id": league_id,
                    "name": f"UEFA cup {league_id}",
                    "type": "Cup",
                },
                "country": {"name": "World", "code": None},
                "seasons": [{"year": 2026, "current": True}],
            }
        ]

    for fixture in (
        "bet_app.apps.core_data.management.commands.sync_football_catalog.fetch",
        "bet_app.apps.core_data.football_refresh.fetch",
    ):
        monkeypatch.setattr(
            fixture,
            Mock(
                side_effect=lambda key, endpoint, **filters: (
                    league_payload(filters["id"])
                    if endpoint == "leagues"
                    else [{"team": {"id": 501, "name": "European club"}}]
                ),
            ),
        )

    call_command("sync_football_catalog", "uefa")
    assert set(Competition.objects.values_list("remote_id", flat=True)) == {2, 3, 848}
    assert not Competition.objects.enabled_for_import().exists()
    cup = Competition.objects.get(remote_id=2)
    cup.active = True
    cup.save(update_fields=["active"])
    Competition.objects.create(
        remote_id=9999, name="Unrelated World cup", type="Cup", active=True
    )
    assert list(Competition.objects.enabled_for_import()) == [cup]

    call_command("refresh_football_catalog")
    assert [
        result["league_id"] for result in FootballCatalogRun.objects.get().results
    ] == [
        cup.remote_id,
        cup.remote_id,
    ]
    assert cup.seasons.get(year=2026).participations.get().team.name == "European club"
    cup.refresh_from_db()
    assert cup.country_id is None
    assert cup.active
