from datetime import UTC
from datetime import datetime

from django.core.management.base import CommandError
from django.db import transaction

from bet_app.apps.core_data.api_football import fetch
from bet_app.apps.core_data.football_catalog import sync_teams

from .models import Match

FIXTURE_STATUSES = {
    "TBD": Match.Status.SCHEDULED,
    "NS": Match.Status.SCHEDULED,
    "1H": Match.Status.LIVE,
    "HT": Match.Status.LIVE,
    "2H": Match.Status.LIVE,
    "ET": Match.Status.LIVE,
    "BT": Match.Status.LIVE,
    "P": Match.Status.LIVE,
    "LIVE": Match.Status.LIVE,
    "SUSP": Match.Status.SUSPENDED,
    "INT": Match.Status.SUSPENDED,
    "FT": Match.Status.FINISHED,
    "AET": Match.Status.FINISHED,
    "PEN": Match.Status.FINISHED,
    "PST": Match.Status.POSTPONED,
    "CANC": Match.Status.CANCELLED,
    "ABD": Match.Status.ABANDONED,
    "AWD": Match.Status.AWARDED,
    "WO": Match.Status.AWARDED,
}


def import_fixtures(api_key, season, date_from, date_to, *, fixture_timezone="UTC"):
    league_id = season.competition.remote_id
    filters = {
        "league": league_id,
        "season": season.year,
        "from": date_from.isoformat(),
        "to": date_to.isoformat(),
        "timezone": fixture_timezone,
    }
    fixtures = fetch(api_key, "fixtures", **filters)
    team_ids = season_team_ids(season)
    issues = []
    refreshed_teams = False
    updates = {}
    for item in fixtures:
        fixture_id = None
        try:
            fixture_id = item["fixture"]["id"]
            home_id, away_id, defaults = fixture_values(
                item,
                fixture_id,
                league_id,
                season.year,
            )
        except CommandError as exc:
            issues.append(f"Fixture {fixture_id}: {exc}")
            continue
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            issues.append(
                f"Fixture {fixture_id}: malformed data or unsupported provider status."
            )
            continue

        required_ids = {home_id, away_id}
        if required_ids.difference(team_ids) and not refreshed_teams:
            refreshed_teams = True
            try:
                teams = fetch(api_key, "teams", league=league_id, season=season.year)
            except CommandError as exc:
                issues.append(f"Could not refresh the teams for this season: {exc}")
            else:
                sync_teams(season, teams)
                team_ids = season_team_ids(season)

        missing_ids = required_ids.difference(team_ids)
        if missing_ids:
            team_list = ", ".join(str(team_id) for team_id in sorted(missing_ids))
            issues.append(
                f"Fixture {fixture_id}: teams missing from season: {team_list}."
            )
            continue

        updates[fixture_id] = {
            **defaults,
            "season": season,
            "home_team_id": team_ids[home_id],
            "away_team_id": team_ids[away_id],
        }

    with transaction.atomic():
        for fixture_id, defaults in sorted(updates.items()):
            Match.objects.update_or_create(remote_id=fixture_id, defaults=defaults)
    return len(updates), issues


def season_team_ids(season):
    return dict(season.participations.values_list("team__remote_id", "team_id"))


def fixture_values(item, fixture_id, league_id, season_year):
    if (item["league"]["id"], item["league"]["season"]) != (league_id, season_year):
        msg = "Returned for a different league or season."
        raise CommandError(msg)
    home_id = item["teams"]["home"]["id"]
    away_id = item["teams"]["away"]["id"]
    if not all(
        type(value) is int and value > 0 for value in (fixture_id, home_id, away_id)
    ):
        msg = "Missing or invalid provider IDs."
        raise CommandError(msg)
    if home_id == away_id:
        msg = "Home and away team IDs are identical."
        raise CommandError(msg)

    fixture = item["fixture"]
    provider_status = fixture["status"]["short"]
    status = FIXTURE_STATUSES[provider_status]
    goals = {}
    penalties = {}
    if status in (Match.Status.FINISHED, Match.Status.AWARDED):
        goals = item.get("goals") or {}
    if provider_status == "PEN":
        penalties = (item.get("score") or {}).get("penalty") or {}

    timestamp = fixture.get("timestamp")
    kickoff = None
    if timestamp is not None and provider_status != "TBD":
        kickoff = datetime.fromtimestamp(timestamp, tz=UTC)
    return (
        home_id,
        away_id,
        {
            "status": status,
            "provider_status": provider_status,
            "kickoff": kickoff,
            "home_goals": goals.get("home"),
            "away_goals": goals.get("away"),
            "home_penalties": penalties.get("home"),
            "away_penalties": penalties.get("away"),
        },
    )
