from django.core.management.base import CommandError
from django.db import transaction

from .models import Competition
from .models import CompetitionSeason
from .models import Country
from .models import Participation
from .models import Team
from .models import Venue


def sync_international_club_cup(league_id, leagues):
    cups = [
        item
        for item in leagues
        if item["league"]["id"] == league_id
        and item["league"]["type"] == Competition.Format.CUP
        and item.get("country", {}).get("name") == "World"
    ]
    if len(cups) != 1:
        msg = f"API-Football returned no unique World cup for league {league_id}."
        raise CommandError(msg)
    sync_leagues(None, cups)
    return cups


@transaction.atomic
def sync_leagues(country, leagues):
    for item in leagues:
        league = item["league"]
        competition, _ = Competition.objects.update_or_create(
            remote_id=league["id"],
            defaults={
                "name": league["name"],
                "country": country,
                "type": league["type"],
                "logo": league.get("logo") or "",
            },
        )
        for season in item["seasons"]:
            fixture_coverage = (season.get("coverage") or {}).get("fixtures") or {}
            CompetitionSeason.objects.update_or_create(
                competition=competition,
                year=season["year"],
                defaults={
                    "current": season["current"],
                    "fixture_statistics_available": fixture_coverage.get(
                        "statistics_fixtures"
                    ),
                },
            )


@transaction.atomic
def sync_teams(season, teams):
    countries_by_name = Country.objects.in_bulk(field_name="name")
    teams_by_id = {item["team"]["id"]: item for item in teams}
    missing_venues = 0
    for team_id, item in teams_by_id.items():
        data = item["team"]
        national = data.get("national")
        team_type = Team.TeamType.UNKNOWN
        if isinstance(national, bool):
            team_type = Team.TeamType.NATIONAL if national else Team.TeamType.CLUB

        defaults = {
            "name": data["name"],
            "code": data.get("code") or "",
            "logo": data.get("logo") or "",
            "founded": data.get("founded"),
            "team_type": team_type,
            "country": countries_by_name.get(data.get("country")),
        }
        venue = item.get("venue") or {}
        if venue.get("id") is None or not venue.get("name"):
            missing_venues += 1
        else:
            defaults["venue"], _ = Venue.objects.update_or_create(
                remote_id=venue["id"],
                defaults={
                    "name": venue["name"],
                    "city": venue.get("city") or "",
                    "capacity": venue.get("capacity"),
                    "surface": venue.get("surface") or "",
                },
            )

        team, _ = Team.objects.update_or_create(remote_id=team_id, defaults=defaults)
        Participation.objects.get_or_create(season=season, team=team)

    return len(teams_by_id), missing_venues
