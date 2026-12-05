import math
from datetime import timedelta

from django.db.models import Q

from .matchday_analysis import HISTORY_DAYS
from .models import Match
from .models import MatchAnalysisSnapshot
from .models import MatchTeamStatistics

CORNER_THRESHOLD = 5
ALERT_PROBABILITY = 0.65
MODEL_VERSION = "corner-pace-v1"
SHADOW_MODEL_VERSION = "corner-pace-v2"
REGULATION_MINUTES = 90
MIN_FORECAST_MINUTE = 15
PRIOR_MINUTES = 60
MIN_RECENT_MINUTES = 10
MAX_RECENT_MINUTES = 20
RECENT_RESULT_COUNT = 2


def team_corner_counts(statistics):
    counts = {}
    for block in statistics:
        try:
            team_id = block["team"]["id"]
            reported = {stat["type"]: stat["value"] for stat in block["statistics"]}
        except (KeyError, TypeError):
            continue
        corners = reported.get("Corner Kicks")
        if type(team_id) is int and type(corners) is int and corners >= 0:
            counts[team_id] = corners
    return counts


def forecast_corners(
    match,
    fixture_status,
    minute,
    team_statistics,
    *,
    shadow=False,
):
    if (
        match.kickoff is None
        or fixture_status not in ("1H", "2H")
        or minute is None
        or not MIN_FORECAST_MINUTE <= minute < REGULATION_MINUTES
    ):
        return {}
    prediction = match.analysis_snapshots.filter(
        kind=(
            MatchAnalysisSnapshot.Kind.PREDICTION_V2
            if shadow
            else MatchAnalysisSnapshot.Kind.PREDICTION
        ),
        captured_at__lt=match.kickoff,
    ).first()
    if prediction is None:
        return {}

    counts = team_corner_counts(team_statistics)
    earlier = match.live_samples.filter(
        elapsed_minute__range=(minute - MAX_RECENT_MINUTES, minute - MIN_RECENT_MINUTES)
    )
    forecast = {}
    for side in MatchTeamStatistics.Side.values:
        team_id = getattr(match, f"{side}_team").remote_id
        corners = counts.get(team_id)
        baseline = getattr(prediction, f"{side}_expected_corners")
        if baseline is None or corners is None:
            continue
        window_corners, window_minutes = corner_window(
            earlier, team_id, corners, minute
        )
        rate = (
            float(baseline) / REGULATION_MINUTES * PRIOR_MINUTES + window_corners
        ) / (PRIOR_MINUTES + window_minutes)
        remaining = rate * (REGULATION_MINUTES - minute)
        needed = CORNER_THRESHOLD - corners
        recent = recent_corner_results(match, getattr(match, f"{side}_team_id"))
        forecast[side] = {
            "version": SHADOW_MODEL_VERSION if shadow else MODEL_VERSION,
            "threshold": CORNER_THRESHOLD,
            "baseline": float(baseline),
            "corners": corners,
            "window_corners": window_corners,
            "window_minutes": window_minutes,
            "expected_remaining": remaining,
            "probability": probability_of_at_least(needed, remaining),
            "recent_results": recent,
        }
    return forecast


def corner_window(earlier, team_id, corners, minute):
    for sample in earlier:
        previous = team_corner_counts(sample.team_statistics).get(team_id)
        if previous is None:
            continue
        if previous <= corners:
            return corners - previous, minute - sample.elapsed_minute
        break
    return corners, minute


def probability_of_at_least(needed, expected):
    if needed <= 0:
        return 1.0
    below = sum(
        math.exp(-expected) * expected**count / math.factorial(count)
        for count in range(needed)
    )
    return max(0.0, 1 - below)


def recent_corner_results(match, team_id):
    latest = list(
        MatchTeamStatistics.objects.filter(
            Q(match__home_team_id=team_id, side=MatchTeamStatistics.Side.HOME)
            | Q(match__away_team_id=team_id, side=MatchTeamStatistics.Side.AWAY),
            match__kickoff__gte=match.kickoff - timedelta(days=HISTORY_DAYS),
            match__kickoff__lt=match.kickoff,
            match__status=Match.Status.FINISHED,
            is_final=True,
        )
        .order_by("-match__kickoff", "-match_id")
        .values("match__remote_id", "corners")[:RECENT_RESULT_COUNT]
    )
    return [
        {"fixture_id": result["match__remote_id"], "corners": result["corners"]}
        for result in latest
    ]


def qualifies_for_alert(forecast):
    recent = forecast["recent_results"]
    return (
        forecast["corners"] < CORNER_THRESHOLD
        and forecast["probability"] >= ALERT_PROBABILITY
        and len(recent) == RECENT_RESULT_COUNT
        and all(result["corners"] is not None for result in recent)
        and any(result["corners"] < CORNER_THRESHOLD for result in recent)
    )
