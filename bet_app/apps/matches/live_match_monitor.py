import os
from datetime import timedelta
from itertools import batched

from django.core.management.base import CommandError
from django.db import transaction
from django.db.models import OuterRef
from django.db.models import Subquery
from django.utils import timezone

from bet_app.apps.core_data.api_football import fetch
from bet_app.apps.core_data.models import Competition

from .corner_forecast import forecast_corners
from .corner_forecast import qualifies_for_alert
from .models import CornerAlert
from .models import LiveMatchSample
from .models import Match

MAX_PROVIDER_MINUTE = 32767
FIXTURE_BATCH_SIZE = 20
PRIORITY_SAMPLE_AGE = timedelta(minutes=3)


def monitor_live_corners(*, priority_only=False):
    league_ids = list(
        Competition.objects.enabled_for_import().values_list("remote_id", flat=True)
    )
    result = {"samples": 0, "alerts": 0, "unknown_fixtures": [], "errors": []}
    if not league_ids:
        return result
    priority_ids = priority_fixture_ids(league_ids) if priority_only else None
    if priority_ids == []:
        return result
    api_key = os.environ.get("API_FOOTBALL_KEY", "").strip()
    if not api_key:
        msg = "Set API_FOOTBALL_KEY before monitoring live corner alerts."
        raise CommandError(msg)

    fixtures = (
        [
            fixture
            for batch in batched(priority_ids, FIXTURE_BATCH_SIZE, strict=False)
            for fixture in fetch(api_key, "fixtures", ids="-".join(map(str, batch)))
        ]
        if priority_only
        else fetch(api_key, "fixtures", live="-".join(map(str, league_ids)))
    )
    fixtures_by_id = {}
    for fixture in fixtures:
        try:
            fixture_id = fixture["fixture"]["id"]
            status = fixture["fixture"]["status"]["short"]
        except (KeyError, TypeError):
            fixture_id = status = None
        if type(fixture_id) is not int or not isinstance(status, str):
            result["errors"].append("The provider returned a malformed live fixture.")
            continue
        if priority_ids is None or fixture_id in priority_ids:
            fixtures_by_id[fixture_id] = fixture

    matches = Match.objects.filter(
        remote_id__in=fixtures_by_id, season__competition__remote_id__in=league_ids
    ).select_related("home_team", "away_team")
    matches_by_id = {match.remote_id: match for match in matches}
    result["unknown_fixtures"] = sorted(fixtures_by_id.keys() - matches_by_id.keys())
    for fixture_id, match in matches_by_id.items():
        fixture = fixtures_by_id[fixture_id]
        team_statistics, player_statistics = collect_details(
            api_key, match, fixture, result
        )
        result["alerts"] += save_sample(
            match, fixture, team_statistics, player_statistics
        )
        result["samples"] += 1
    return result


def priority_fixture_ids(league_ids):
    latest = LiveMatchSample.objects.filter(match_id=OuterRef("match_id")).values("pk")[
        :1
    ]
    samples = LiveMatchSample.objects.filter(
        match__season__competition__remote_id__in=league_ids,
        captured_at__gte=timezone.now() - PRIORITY_SAMPLE_AGE,
        pk=Subquery(latest),
    ).values_list("match__remote_id", "forecasts")
    return sorted(
        fixture_id
        for fixture_id, forecasts in samples
        if any(qualifies_for_alert(forecast) for forecast in forecasts.values())
    )


def collect_details(api_key, match, fixture, result):
    fixture_id = match.remote_id
    if "events" not in fixture:
        fixture["events"] = read_live_feed(
            api_key, "fixtures/events", fixture_id, result
        )
    if not fixture.get("lineups"):
        previous = match.live_samples.first()
        fixture["lineups"] = (
            previous.fixture.get("lineups") if previous else None
        ) or (read_live_feed(api_key, "fixtures/lineups", fixture_id, result))
    team_statistics = fixture.pop("statistics", None)
    if team_statistics is None:
        team_statistics = read_live_feed(
            api_key, "fixtures/statistics", fixture_id, result
        )
    player_statistics = fixture.pop("players", None)
    if player_statistics is None:
        player_statistics = read_live_feed(
            api_key, "fixtures/players", fixture_id, result
        )
    return team_statistics, player_statistics


def read_live_feed(api_key, endpoint, fixture_id, result):
    try:
        return fetch(api_key, endpoint, fixture=fixture_id)
    except CommandError as exc:
        result["errors"].append(f"Fixture {fixture_id}: {exc}")
        return []


@transaction.atomic
def save_sample(match, fixture, team_statistics, player_statistics):
    status = fixture["fixture"]["status"]
    minute = status.get("elapsed")
    if type(minute) is not int or not 0 <= minute <= MAX_PROVIDER_MINUTE:
        minute = None
    forecasts = forecast_corners(match, status["short"], minute, team_statistics)
    sample = LiveMatchSample.objects.create(
        match=match,
        elapsed_minute=minute,
        rivalry_label=match.rivalry_label,
        fixture=fixture,
        team_statistics=team_statistics,
        player_statistics=player_statistics,
        forecasts=forecasts,
        shadow_forecasts=forecast_corners(
            match,
            status["short"],
            minute,
            team_statistics,
            shadow=True,
        ),
    )
    created_count = 0
    for side, forecast in forecasts.items():
        if qualifies_for_alert(forecast):
            _, created = CornerAlert.objects.get_or_create(
                match=match,
                side=side,
                threshold=forecast["threshold"],
                defaults={"sample": sample, "probability": forecast["probability"]},
            )
            created_count += created
    return created_count
