from itertools import pairwise
from statistics import mean

from django.db.models import OuterRef
from django.db.models import Subquery
from django.utils import timezone

from bet_app.apps.core_data.models import Competition

from .corner_forecast import probability_of_at_least
from .models import LiveMatchSample
from .models import YellowCardForecast
from .yellow_cards import ALERT_PROBABILITY
from .yellow_cards import ANCHOR_MINUTE
from .yellow_cards import FRESH_SAMPLE_AGE
from .yellow_cards import MAX_QUIET_CARDS
from .yellow_cards import MIN_BASELINE_MATCHES
from .yellow_cards import MIN_BURST_CARDS
from .yellow_cards import PRIOR_MINUTES
from .yellow_cards import REGULATION_MINUTES
from .yellow_cards import TARGETS
from .yellow_cards import league_card_baseline
from .yellow_cards import save_yellow_card_forecast
from .yellow_cards import team_yellow_cards

WINDOW = 12
GLOBAL_AVERAGE = 3.8
EARLY_THRESHOLD = 0.70
V2_START = 52
V2_END = 85
V3_START = 50
V3_END = 82
HALFTIME_MINUTE = 45
DELIVERY_END_MINUTE = 88


def evaluate_regimes(minute, counts, history, baseline):
    """Return independent candidate forecasts and their gate outcomes."""
    total = sum(counts)
    if total >= max(TARGETS):
        return {"V2": "ALL_TARGETS_MET", "V3": "ALL_TARGETS_MET"}
    recent = [row for row in history if minute - WINDOW <= row[0] <= minute]
    observations = [*recent, (minute, counts)]
    if any(
        any(new < old for new, old in zip(after, before, strict=True))
        for (_, before), (_, after) in pairwise(observations)
    ):
        return {"V2": "NON_MONOTONIC", "V3": "NON_MONOTONIC"}

    recent = [row for row in recent if row[0] < minute]
    return {
        "V2": halftime_regime(minute, history, recent, total, baseline),
        "V3": rolling_regime(minute, recent, total, baseline),
    }


def halftime_regime(minute, history, recent, total, baseline):
    if not V2_START <= minute <= V2_END:
        return "OUTSIDE_WINDOW"
    anchors = [
        row
        for row in history
        if HALFTIME_MINUTE <= row[0] <= V3_START and sum(row[1]) <= 1
    ]
    if not anchors:
        early = next(
            (row for row in history if HALFTIME_MINUTE <= row[0] < V2_START), None
        )
        if early is None or sum(early[1]) > MAX_QUIET_CARDS:
            return "NO_QUIET_HALFTIME_ANCHOR"
        anchors = [early]
    anchor = anchors[-1]
    lookback = next((row for row in recent if row[0] >= anchor[0]), None)
    return estimate_regime(minute, lookback, total, baseline)


def rolling_regime(minute, recent, total, baseline):
    if not V3_START <= minute <= V3_END:
        return "OUTSIDE_WINDOW"
    lookback = recent[0] if recent else None
    if lookback is not None and sum(lookback[1]) > MAX_QUIET_CARDS:
        return "BASELINE_NOT_QUIET"
    return estimate_regime(minute, lookback, total, baseline)


def estimate_regime(minute, lookback, total, baseline):
    if lookback is None:
        return "NO_LOOKBACK"
    delta = total - sum(lookback[1])
    if delta < MIN_BURST_CARDS:
        return "BURST_BELOW_TWO"
    remaining = max(1, REGULATION_MINUTES - minute)
    burst_rate = delta / max(3, minute - lookback[0])
    low_history = len(baseline) < MIN_BASELINE_MATCHES
    average = GLOBAL_AVERAGE if low_history else mean(baseline.values())
    league_rate = average / REGULATION_MINUTES
    blended_rate = (remaining * burst_rate + PRIOR_MINUTES * league_rate) / (
        remaining + PRIOR_MINUTES
    )
    expected = remaining * blended_rate
    return {
        "probabilities": {
            str(target): probability_of_at_least(target - total, expected)
            for target in TARGETS
            if target > total
        },
        "lookback_minute": lookback[0],
        "burst_cards": delta,
        "low_history": low_history,
        "league_expected_total": average,
        "expected_remaining": expected,
    }


def analyze_live_yellow_cards():
    now = timezone.now()
    latest_sample = LiveMatchSample.objects.filter(match_id=OuterRef("match_id"))
    samples = LiveMatchSample.objects.filter(
        pk=Subquery(latest_sample.values("pk")[:1]),
        match__season__competition__in=Competition.objects.enabled_for_import(),
        captured_at__range=(now - FRESH_SAMPLE_AGE, now),
        elapsed_minute__range=(V3_START, V3_END),
        fixture__fixture__status__short="2H",
        yellow_card_forecast__isnull=True,
    ).select_related("match__home_team", "match__away_team")
    forecasts, alerts = 0, 0
    for sample in samples:
        forecast = estimate_live_v3(sample)
        if forecast:
            created_forecast, created_alert = save_yellow_card_forecast(
                sample,
                forecast,
                minimum=v3_threshold(sample.elapsed_minute),
            )
            forecasts += created_forecast
            alerts += created_alert
    return {"forecasts": forecasts, "alerts": alerts}


def v3_threshold(minute):
    return EARLY_THRESHOLD if minute < ANCHOR_MINUTE else ALERT_PROBABILITY


def estimate_live_v3(sample):
    match = sample.match
    minute = sample.elapsed_minute
    counts = team_yellow_cards(sample, match=match)
    if match.kickoff is None or counts is None or sum(counts) >= max(TARGETS):
        return None
    prior_samples = match.live_samples.filter(
        elapsed_minute__range=(minute - WINDOW, minute),
        captured_at__lt=sample.captured_at,
        fixture__fixture__status__short="2H",
    ).order_by("captured_at", "pk")
    history = [
        (prior.elapsed_minute, prior_counts)
        for prior in prior_samples
        if (prior_counts := team_yellow_cards(prior, match=match)) is not None
    ]
    baseline = league_card_baseline(match)
    result = evaluate_regimes(minute, counts, history, baseline)["V3"]
    if isinstance(result, str):
        return None
    return {
        "version": YellowCardForecast.Version.V3,
        "current_cards": sum(counts),
        "quiet_minute": result["lookback_minute"],
        "quiet_cards": sum(counts) - result["burst_cards"],
        "burst_start_minute": result["lookback_minute"],
        "burst_cards": result["burst_cards"],
        "league_expected_total": result["league_expected_total"],
        "baseline_fixture_ids": [] if result["low_history"] else list(baseline),
        "expected_remaining": result["expected_remaining"],
        "probabilities": result["probabilities"],
    }
