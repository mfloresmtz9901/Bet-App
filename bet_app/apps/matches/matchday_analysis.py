from datetime import datetime
from datetime import time
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.db.models import Avg
from django.db.models import Case
from django.db.models import DecimalField
from django.db.models import Exists
from django.db.models import F
from django.db.models import OuterRef
from django.db.models import When
from django.utils import timezone

from bet_app.apps.core_data.models import Competition

from .fixture_refresh import SCHEDULE_TIMEZONE
from .models import Match
from .models import MatchAnalysisSnapshot
from .models import MatchTeamStatistics
from .regulation_baseline import record_regulation_baseline

HISTORY_DAYS = 15


def record_matchday_analysis(collection_started_at, *, predictions_only=False):
    local_timezone = ZoneInfo(SCHEDULE_TIMEZONE)
    date = timezone.localdate(collection_started_at, timezone=local_timezone)
    start = datetime.combine(date, time.min, tzinfo=local_timezone)
    end = start + timedelta(days=1)
    matches = Match.objects.filter(
        season__competition__in=Competition.objects.enabled_for_import(),
        kickoff__gte=start,
        kickoff__lt=end,
    ).prefetch_related("statistics")
    if predictions_only:
        predictions = MatchAnalysisSnapshot.objects.filter(match_id=OuterRef("pk"))
        complete = Exists(
            predictions.filter(kind=MatchAnalysisSnapshot.Kind.PREDICTION)
        ) & Exists(predictions.filter(kind=MatchAnalysisSnapshot.Kind.PREDICTION_V2))
        matches = matches.filter(
            ~complete,
            status=Match.Status.SCHEDULED,
            kickoff__gt=collection_started_at,
        )
        if not matches.exists():
            return 0, 0
    historical_corners = dict(
        MatchTeamStatistics.objects.filter(
            match__kickoff__gte=start - timedelta(days=HISTORY_DAYS),
            match__kickoff__lt=start,
            match__status=Match.Status.FINISHED,
            is_final=True,
            corners__isnull=False,
        )
        .annotate(
            team_id=Case(
                When(side=MatchTeamStatistics.Side.HOME, then=F("match__home_team_id")),
                default=F("match__away_team_id"),
            ),
        )
        .values("team_id")
        .annotate(average=Avg("corners", output_field=DecimalField()))
        .values_list("team_id", "average")
    )
    predictions = observations = 0
    for match in matches:
        if match.status == Match.Status.SCHEDULED and match.kickoff > timezone.now():
            record_regulation_baseline(match, timezone.now())
            home = historical_corners.get(match.home_team_id)
            away = historical_corners.get(match.away_team_id)
            if home is not None or away is not None:
                _, created = MatchAnalysisSnapshot.objects.get_or_create(
                    match=match,
                    kind=MatchAnalysisSnapshot.Kind.PREDICTION,
                    defaults={
                        "match_status": match.status,
                        "home_expected_corners": round(home, 2)
                        if home is not None
                        else None,
                        "away_expected_corners": round(away, 2)
                        if away is not None
                        else None,
                    },
                )
                predictions += created
        elif match.status in (Match.Status.LIVE, Match.Status.FINISHED):
            observations += record_observation(match, collection_started_at)
    return predictions, observations


def record_observation(match, collection_started_at):
    finished = match.status == Match.Status.FINISHED
    corners = {
        stats.side: stats.corners
        for stats in match.statistics.all()
        if stats.is_final == finished
        and (finished or stats.updated_at >= collection_started_at)
    }
    if all(value is None for value in corners.values()):
        return False

    prediction = match.analysis_snapshots.filter(
        kind=MatchAnalysisSnapshot.Kind.PREDICTION
    ).first()
    values = {
        "match_status": match.status,
        "home_expected_corners": prediction.home_expected_corners
        if prediction
        else None,
        "away_expected_corners": prediction.away_expected_corners
        if prediction
        else None,
        "home_corners": corners.get(MatchTeamStatistics.Side.HOME),
        "away_corners": corners.get(MatchTeamStatistics.Side.AWAY),
    }
    latest = match.analysis_snapshots.filter(
        kind=MatchAnalysisSnapshot.Kind.OBSERVATION
    ).first()
    if latest and all(
        getattr(latest, field) == value for field, value in values.items()
    ):
        return False
    MatchAnalysisSnapshot.objects.create(
        match=match, kind=MatchAnalysisSnapshot.Kind.OBSERVATION, **values
    )
    return True
