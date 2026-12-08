import os
from datetime import timedelta
from itertools import batched

from django.conf import settings
from django.core.management.base import CommandError
from django.db import transaction
from django.db.models import OuterRef
from django.db.models import Subquery
from django.utils import timezone

from bet_app.apps.core_data.api_football import fetch
from bet_app.apps.core_data.models import Competition

from .corner_forecast import forecast_corners
from .corner_forecast import qualifies_for_alert
from .corner_markets import MAX_QUOTE_AGE
from .corner_markets import can_capture_corner_markets
from .corner_markets import save_corner_market_snapshot
from .models import CornerAlert
from .models import LiveMatchSample
from .models import Match

MAX_PROVIDER_MINUTE = 32767
FIXTURE_BATCH_SIZE = 20
PRIORITY_SAMPLE_AGE = timedelta(minutes=3)
CORNER_ODDS_TIMEOUT_SECONDS = 5


def monitor_live_corners(
    *, priority_only=False, publish_market_alerts=False, on_market_alert=None
):
    league_ids = list(
        Competition.objects.enabled_for_import().values_list("remote_id", flat=True)
    )
    result = {"samples": 0, "alerts": 0, "unknown_fixtures": [], "errors": []}
    if not league_ids:
        return result
    priority_ids = (
        priority_fixture_ids(league_ids, include_markets=publish_market_alerts)
        if priority_only
        else None
    )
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
        market_observation = collect_corner_market_quotes(
            api_key, fixture, result, publish_market_alerts=publish_market_alerts
        )
        created_count, market_alert = save_sample(
            match,
            fixture,
            team_statistics,
            player_statistics,
            market_observation=market_observation,
        )
        result["alerts"] += created_count
        result["samples"] += 1
        if market_alert is not None and on_market_alert is not None:
            updated_at = market_alert.sample.corner_market_snapshot.provider_updated_at
            expires = updated_at + MAX_QUOTE_AGE
            transaction.on_commit(
                lambda alert_id=market_alert.pk, expires=expires: on_market_alert(
                    alert_id, expires
                ),
                robust=True,
            )
    return result


def priority_fixture_ids(league_ids, *, include_markets=False):
    latest = LiveMatchSample.objects.filter(match_id=OuterRef("match_id")).values("pk")[
        :1
    ]
    samples = LiveMatchSample.objects.filter(
        match__season__competition__remote_id__in=league_ids,
        captured_at__gte=timezone.now() - PRIORITY_SAMPLE_AGE,
        pk=Subquery(latest),
    ).values_list("match__remote_id", "forecasts", "corner_market_snapshot__candidate")
    return sorted(
        fixture_id
        for fixture_id, forecasts, candidate in samples
        if (include_markets and candidate)
        or any(qualifies_for_alert(forecast) for forecast in forecasts.values())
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


def collect_corner_market_quotes(api_key, fixture, result, *, publish_market_alerts):
    metadata = fixture["fixture"]
    capture = settings.CORNER_MARKET_SHADOW_ENABLED or publish_market_alerts
    if not capture or not can_capture_corner_markets(metadata["status"]):
        return None
    fixture_id = metadata["id"]
    try:
        quotes = fetch(
            api_key,
            "odds/live",
            fixture=fixture_id,
            request_timeout=CORNER_ODDS_TIMEOUT_SECONDS,
        )
    except CommandError as exc:
        result["errors"].append(f"Fixture {fixture_id}: {exc}")
        quotes = None
    return quotes, timezone.now(), publish_market_alerts


@transaction.atomic
def save_sample(
    match,
    fixture,
    team_statistics,
    player_statistics,
    *,
    market_observation=None,
):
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
    market_alert = None
    if market_observation is not None:
        quotes, checked_at, publish = market_observation
        snapshot = save_corner_market_snapshot(sample, quotes, checked_at)
        if publish and snapshot.candidate:
            market_alert = create_market_alert(snapshot)
            created_count += market_alert is not None
    for side, forecast in forecasts.items():
        if qualifies_for_alert(forecast):
            _, created = CornerAlert.objects.get_or_create(
                match=match,
                side=side,
                threshold=forecast["threshold"],
                version=CornerAlert.Version.V1,
                defaults={"sample": sample, "probability": forecast["probability"]},
            )
            created_count += created
    return created_count, market_alert


def create_market_alert(snapshot):
    candidate = snapshot.candidate
    alert, created = CornerAlert.objects.get_or_create(
        match=snapshot.sample.match,
        side=candidate["scope"],
        threshold=candidate["current_corners"] + candidate["required_corners"],
        version=CornerAlert.Version.V3,
        defaults={"sample": snapshot.sample, "probability": candidate["probability"]},
    )
    return alert if created else None
