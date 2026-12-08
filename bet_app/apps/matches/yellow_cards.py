from datetime import timedelta
from statistics import mean

from django.db import transaction
from django.db.models import Count
from django.db.models import Q
from django.db.models import Sum

from .corner_forecast import REGULATION_MINUTES
from .corner_forecast import probability_of_at_least
from .models import Match
from .models import YellowCardAlert
from .models import YellowCardForecast

TARGETS = (3, 4, 5)
ALERT_PROBABILITY = 0.65
TEAM_COUNT = 2
ANCHOR_MINUTE = 60
ANCHOR_MARGIN_MINUTES = 5
MAX_QUIET_CARDS = 1
LAST_ALERT_MINUTE = 85
BURST_WINDOW_MINUTES = 10
MIN_BURST_CARDS = 2
PRIOR_MINUTES = 15
MIN_BASELINE_MATCHES = 5
MAX_BASELINE_MATCHES = 20
FRESH_SAMPLE_AGE = timedelta(minutes=5)
# Leave enough time for a prior fixture to finish before the target kicks off.
HISTORICAL_FINISH_BUFFER = timedelta(hours=3)


def estimate_yellow_cards(sample, *, baseline=None):
    minute = sample.elapsed_minute
    if not is_yellow_card_sample(sample) or sample.match.kickoff is None:
        return None
    current_counts = team_yellow_cards(sample)
    if current_counts is None or sum(current_counts) >= max(TARGETS):
        return None
    activity = recent_card_activity(sample, current_counts)
    if activity is None:
        return None
    if baseline is None:
        baseline = league_card_baseline(sample.match)
    if len(baseline) < MIN_BASELINE_MATCHES:
        return None

    current_cards = sum(current_counts)
    league_expected_total = mean(baseline.values())
    burst_minutes = minute - activity["burst_start_minute"]
    cards_per_minute = (
        league_expected_total / REGULATION_MINUTES * PRIOR_MINUTES
        + activity["burst_cards"]
    ) / (PRIOR_MINUTES + burst_minutes)
    expected_remaining = cards_per_minute * (REGULATION_MINUTES - minute)
    return {
        **activity,
        "current_cards": current_cards,
        "league_expected_total": league_expected_total,
        "baseline_fixture_ids": list(baseline),
        "expected_remaining": expected_remaining,
        "probabilities": {
            str(target): probability_of_at_least(
                target - current_cards, expected_remaining
            )
            for target in TARGETS
            if target > current_cards
        },
    }


def is_yellow_card_sample(
    sample,
    *,
    first_minute=ANCHOR_MINUTE,
    last_minute=LAST_ALERT_MINUTE,
):
    minute = sample.elapsed_minute
    return (
        minute is not None
        and first_minute <= minute <= last_minute
        and sample.fixture.get("fixture", {}).get("status", {}).get("short") == "2H"
    )


def recent_card_activity(sample, current_counts):
    minute = sample.elapsed_minute
    first_anchor_minute = ANCHOR_MINUTE - ANCHOR_MARGIN_MINUTES
    last_anchor_minute = ANCHOR_MINUTE + ANCHOR_MARGIN_MINUTES
    previous = sample.match.live_samples.filter(
        elapsed_minute__gte=min(first_anchor_minute, minute - BURST_WINDOW_MINUTES),
        elapsed_minute__lt=minute,
        captured_at__lt=sample.captured_at,
    ).order_by("elapsed_minute", "captured_at", "pk")
    observations = [
        (earlier.elapsed_minute, counts)
        for earlier in previous
        if (counts := team_yellow_cards(earlier, match=sample.match)) is not None
    ]
    quiet = min(
        (
            row
            for row in observations
            if first_anchor_minute <= row[0] <= last_anchor_minute
        ),
        key=lambda row: abs(row[0] - ANCHOR_MINUTE),
        default=None,
    )
    if quiet is None or sum(quiet[1]) > MAX_QUIET_CARDS:
        return None

    for prior_minute, prior_counts in observations:
        if prior_minute < max(quiet[0], minute - BURST_WINDOW_MINUTES):
            continue
        new_cards = sum(current_counts) - sum(prior_counts)
        if new_cards >= MIN_BURST_CARDS and all(
            current >= prior
            for current, prior in zip(current_counts, prior_counts, strict=True)
        ):
            return {
                "quiet_minute": quiet[0],
                "quiet_cards": sum(quiet[1]),
                "burst_start_minute": prior_minute,
                "burst_cards": new_cards,
            }
    return None


def team_yellow_cards(sample, *, match=None):
    match = match or sample.match
    team_ids = (match.home_team.remote_id, match.away_team.remote_id)
    counts = {}
    for block in sample.team_statistics:
        try:
            team_id = block["team"]["id"]
            cards = next(
                stat["value"]
                for stat in block["statistics"]
                if stat["type"] == "Yellow Cards"
            )
        except (KeyError, TypeError, StopIteration):
            continue
        if type(team_id) is int and type(cards) is int and cards >= 0:
            counts[team_id] = cards
    if all(team_id in counts for team_id in team_ids):
        return tuple(counts[team_id] for team_id in team_ids)
    return None


def final_yellow_card_totals(matches):
    final_counts = Q(statistics__is_final=True, statistics__yellow_cards__isnull=False)
    return (
        matches.filter(status=Match.Status.FINISHED, provider_status="FT")
        .annotate(
            reported_sides=Count("statistics", filter=final_counts),
            total_cards=Sum("statistics__yellow_cards", filter=final_counts),
        )
        .filter(reported_sides=TEAM_COUNT)
    )


def league_card_baseline(match):
    history = final_yellow_card_totals(
        Match.objects.filter(
            season_id=match.season_id,
            kickoff__lt=match.kickoff - HISTORICAL_FINISH_BUFFER,
        )
    )
    return dict(
        history.order_by("-kickoff", "-pk").values_list("remote_id", "total_cards")[
            :MAX_BASELINE_MATCHES
        ]
    )


def alert_target(probabilities, *, minimum=ALERT_PROBABILITY):
    return max(
        (int(target) for target, chance in probabilities.items() if chance >= minimum),
        default=None,
    )


@transaction.atomic
def save_yellow_card_forecast(sample, estimate, *, minimum=ALERT_PROBABILITY):
    forecast, created = YellowCardForecast.objects.get_or_create(
        sample=sample, defaults=estimate
    )
    target = alert_target(forecast.probabilities, minimum=minimum)
    if target is None:
        return created, False

    _, alerted = YellowCardAlert.objects.get_or_create(
        match_id=sample.match_id, defaults={"forecast": forecast, "target": target}
    )
    return created, alerted
