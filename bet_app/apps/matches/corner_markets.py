from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from decimal import InvalidOperation

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .corner_forecast import MIN_FORECAST_MINUTE
from .corner_forecast import MODEL_VERSION
from .corner_forecast import REGULATION_MINUTES
from .corner_forecast import probability_of_at_least
from .models import LiveCornerMarketSnapshot

# API-Football in-play market IDs. Other periods and settlement types use
# distinct IDs, including the three-way "Match Corners" market (20).
MARKET_SCOPES = {37: "match", 169: "home", 176: "away"}
MAX_QUOTE_AGE = timedelta(seconds=90)
MAX_MARKET_MINUTE = 81
MAX_CORNER_LINE = 100
MAX_DECIMAL_ODDS = 10000
MIN_CANDIDATE_PROBABILITY = 0.62
MIN_CANDIDATE_ODDS = 1.65
MIN_PROBABILITY_EDGE = 0.06


def can_capture_corner_markets(status):
    minute = status.get("elapsed")
    return (
        status["short"] in ("1H", "2H")
        and type(minute) is int
        and MIN_FORECAST_MINUTE <= minute <= MAX_MARKET_MINUTE
    )


def save_corner_market_snapshot(sample, payload, checked_at):
    scopes = corner_scopes(sample.forecasts)
    quote_status, updated_at, provider_minute, quotes = quote_evidence(
        payload, sample.match.remote_id, sample.elapsed_minute, checked_at
    )
    candidates = []
    if quote_status == LiveCornerMarketSnapshot.QuoteStatus.AVAILABLE:
        for quote in quotes:
            counts = scopes.get(quote["scope"])
            if counts is None:
                continue
            forecast = score_line(Decimal(quote["line"]), *counts)
            if forecast is None:
                continue
            quote.update(forecast)
            if qualifies(quote):
                candidates.append(quote)

    return LiveCornerMarketSnapshot.objects.create(
        sample=sample,
        checked_at=checked_at,
        provider_updated_at=updated_at,
        provider_minute=provider_minute,
        quote_status=quote_status,
        quotes=quotes,
        offset_forecasts=offset_forecasts(scopes, sample.elapsed_minute),
        candidate=max(candidates, key=expected_return, default={}),
    )


def corner_scopes(forecasts):
    scopes = {
        side: (forecast["corners"], forecast["expected_remaining"])
        for side, forecast in forecasts.items()
    }
    if "home" in scopes and "away" in scopes:
        home_count, home_remaining = scopes["home"]
        away_count, away_remaining = scopes["away"]
        scopes["match"] = (home_count + away_count, home_remaining + away_remaining)
    return scopes


def quote_evidence(payload, fixture_id, minute, checked_at):
    status = LiveCornerMarketSnapshot.QuoteStatus
    if payload is None:
        return status.UNAVAILABLE, None, None, []

    entries = []
    for row in payload:
        fixture = row.get("fixture") if isinstance(row, dict) else None
        if isinstance(fixture, dict) and fixture.get("id") == fixture_id:
            entries.append(row)
    if len(entries) != 1:
        return status.NO_MARKETS, None, None, []

    entry = entries[0]
    updated_at = provider_timestamp(entry.get("update"))
    fixture_status = entry["fixture"].get("status")
    provider_minute = (
        fixture_status.get("elapsed") if isinstance(fixture_status, dict) else None
    )
    if (
        type(provider_minute) is not int
        or not 0 <= provider_minute <= REGULATION_MINUTES
    ):
        provider_minute = None

    quotes = parse_quotes(entry.get("odds"))
    flags = entry.get("status")
    if not isinstance(flags, dict) or any(
        flags.get(key) is not False for key in ("stopped", "blocked", "finished")
    ):
        state = status.BLOCKED
    elif updated_at is None or not (
        timedelta() <= checked_at - updated_at <= MAX_QUOTE_AGE
    ):
        state = status.STALE
    elif provider_minute is None or abs(provider_minute - minute) > 1:
        state = status.OUT_OF_SYNC
    else:
        state = status.AVAILABLE if quotes else status.NO_MARKETS
    return state, updated_at, provider_minute, quotes


def provider_timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        updated_at = parse_datetime(value)
    except ValueError:
        return None
    return updated_at if updated_at and timezone.is_aware(updated_at) else None


def parse_quotes(markets):
    if not isinstance(markets, list):
        return []
    offers_by_line = defaultdict(list)
    for market in markets:
        if not isinstance(market, dict) or type(market.get("id")) is not int:
            continue
        scope = MARKET_SCOPES.get(market["id"])
        values = market.get("values")
        if scope is None or not isinstance(values, list):
            continue
        for offer in values:
            if not isinstance(offer, dict) or offer.get("value") != "Over":
                continue
            line = decimal_value(offer.get("handicap"))
            odds = decimal_value(offer.get("odd"))
            if (
                line is None
                or not Decimal("0.5") <= line < MAX_CORNER_LINE
                or line % 1 != Decimal("0.5")
                or odds is None
                or not 1 < odds <= MAX_DECIMAL_ODDS
            ):
                continue
            offers_by_line[scope, line].append(
                {
                    "scope": scope,
                    "market_id": market["id"],
                    "line": f"{line:.1f}",
                    "decimal_odds": float(odds),
                    "main": offer.get("main") is True,
                    "suspended": offer.get("suspended") is not False,
                }
            )

    quotes = []
    for offers in offers_by_line.values():
        main_offers = [offer for offer in offers if offer["main"]]
        preferred = main_offers or offers
        quote = preferred[0]
        if any(offer != quote for offer in preferred):
            quotes.extend(dict(offer, ambiguous=True) for offer in preferred)
        else:
            quotes.append(quote)
    return quotes


def decimal_value(value):
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def score_line(line, corners, expected_remaining):
    required = int(line) + 1 - corners
    if required <= 0:
        return None
    return {
        "pace_model": MODEL_VERSION,
        "current_corners": corners,
        "required_corners": required,
        "expected_remaining": expected_remaining,
        "probability": probability_of_at_least(required, expected_remaining),
    }


def offset_forecasts(scopes, minute):
    return [
        {
            "scope": scope,
            "line": str(corners + offset),
            **score_line(corners + offset, corners, expected_remaining),
        }
        for scope, (corners, expected_remaining) in scopes.items()
        for offset, last_minute in ((Decimal("1.5"), 81), (Decimal("2.5"), 72))
        if minute <= last_minute
    ]


def qualifies(quote):
    return (
        not quote["suspended"]
        and not quote.get("ambiguous")
        and quote["decimal_odds"] >= MIN_CANDIDATE_ODDS
        and quote["probability"] >= MIN_CANDIDATE_PROBABILITY
        and quote["probability"] - 1 / quote["decimal_odds"] >= MIN_PROBABILITY_EDGE
    )


def expected_return(quote):
    return quote["probability"] * quote["decimal_odds"] - 1
