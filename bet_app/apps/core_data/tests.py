from http import HTTPStatus
from unittest.mock import Mock
from unittest.mock import call

import pytest
from django.core.management import call_command
from django.db import IntegrityError
from django.db import transaction
from django.test import TestCase
from django.urls import reverse

from bet_app.apps.core_data.management.commands.sync_football_catalog import Command
from bet_app.apps.core_data.models import Competition
from bet_app.apps.core_data.models import CompetitionSeason
from bet_app.apps.core_data.models import Country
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
    monkeypatch.setattr(Command, "fetch", fetch)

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
