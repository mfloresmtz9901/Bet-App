from datetime import timedelta
from decimal import Decimal

from django.db.models import Q

from bet_app.apps.core_data.models import Competition

from .models import Match
from .models import MatchAnalysisSnapshot
from .models import MatchTeamStatistics

HISTORY_MATCHES = 8
MIN_MATCH_HISTORY = 3
BOOTSTRAP_DAYS = 15
MIN_BOOTSTRAP_HISTORY = 2


def record_regulation_baseline(match, captured_at):
    if (
        match.kickoff <= captured_at
        or match.analysis_snapshots.filter(
            kind=MatchAnalysisSnapshot.Kind.PREDICTION_V2,
        ).exists()
    ):
        return

    values = {}
    evidence = {}
    for side in MatchTeamStatistics.Side.values:
        team_id = getattr(match, f"{side}_team_id")
        average, inputs = regulation_corner_average(team_id, captured_at)
        values[f"{side}_expected_corners"] = average
        evidence[side] = inputs

    if any(average is not None for average in values.values()):
        MatchAnalysisSnapshot.objects.get_or_create(
            match=match,
            kind=MatchAnalysisSnapshot.Kind.PREDICTION_V2,
            defaults={
                **values,
                "match_status": match.status,
                "baseline_evidence": evidence,
            },
        )


def regulation_corner_average(team_id, captured_at):
    history = list(
        MatchTeamStatistics.objects.filter(
            Q(match__home_team_id=team_id, side=MatchTeamStatistics.Side.HOME)
            | Q(match__away_team_id=team_id, side=MatchTeamStatistics.Side.AWAY),
            match__season__competition__type=Competition.Format.LEAGUE,
            match__kickoff__lt=captured_at,
            match__status=Match.Status.FINISHED,
            match__provider_status="FT",
            is_final=True,
            updated_at__lte=captured_at,
            corners__isnull=False,
        )
        .order_by("-match__kickoff", "-match_id")
        .values_list("match__remote_id", "match__kickoff", "corners")[:HISTORY_MATCHES]
    )
    method = "last_matches"
    minimum = MIN_MATCH_HISTORY
    if len(history) < MIN_MATCH_HISTORY:
        cutoff = captured_at - timedelta(days=BOOTSTRAP_DAYS)
        history = [row for row in history if row[1] >= cutoff]
        method = "recent_dates"
        minimum = MIN_BOOTSTRAP_HISTORY

    evidence = {
        "method": method,
        "fixture_ids": [fixture_id for fixture_id, _, _ in history],
        "sample_size": len(history),
    }
    average = None
    if len(history) >= minimum:
        average = round(
            Decimal(sum(corners for _, _, corners in history)) / len(history), 2
        )
    return average, evidence
