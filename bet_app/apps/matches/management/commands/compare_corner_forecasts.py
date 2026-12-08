from datetime import timedelta
from statistics import mean

from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db.models import F
from django.db.models import Prefetch
from django.utils import timezone

from bet_app.apps.matches.corner_forecast import ALERT_PROBABILITY
from bet_app.apps.matches.corner_forecast import CORNER_THRESHOLD
from bet_app.apps.matches.models import LiveMatchSample
from bet_app.apps.matches.models import Match
from bet_app.apps.matches.models import MatchAnalysisSnapshot
from bet_app.apps.matches.models import MatchTeamStatistics

TARGET_MINUTE = 60
MINUTE_TOLERANCE = 5
PREDICTION_KINDS = (
    MatchAnalysisSnapshot.Kind.PREDICTION,
    MatchAnalysisSnapshot.Kind.PREDICTION_V2,
)


class Command(BaseCommand):
    help = "Compare stored v1 and v2 corner forecasts on finished regulation matches."

    def add_arguments(self, parser):
        parser.add_argument(
            "--days", type=int, default=30, help="Lookback days (default 30)."
        )

    def handle(self, *args, days, **options):
        if days <= 0:
            msg = "--days must be positive."
            raise CommandError(msg)

        matches = finished_matches(timezone.now() - timedelta(days=days))
        baselines = []
        live = []
        for match in matches:
            predictions = {snapshot.kind: snapshot for snapshot in match.predictions}
            samples = sorted(
                match.comparison_samples,
                key=lambda sample: (
                    abs(sample.elapsed_minute - TARGET_MINUTE),
                    sample.captured_at,
                    sample.pk,
                ),
            )
            for stats in match.final_corner_counts:
                counts = [
                    getattr(
                        predictions.get(kind), f"{stats.side}_expected_corners", None
                    )
                    for kind in PREDICTION_KINDS
                ]
                if all(count is not None for count in counts):
                    baselines.append((*counts, stats.corners))
                probabilities = paired_forecast(samples, stats.side)
                if probabilities is not None:
                    live.append((*probabilities, stats.corners >= CORNER_THRESHOLD))

        self.stdout.write(f"Finished regulation fixtures checked: {len(matches)}.")
        self.stdout.write(f"Paired pre-match team estimates: {len(baselines)}.")
        self.stdout.write(
            f"Paired live team forecasts near minute {TARGET_MINUTE}: {len(live)}."
        )
        for index, version in enumerate(("v1", "v2")):
            if baselines:
                error = mean(abs(row[index] - row[2]) for row in baselines)
                self.stdout.write(
                    f"{version} pre-match mean absolute error: {error:.3f} corners."
                )
            if live:
                brier = mean((row[index] - row[2]) ** 2 for row in live)
                flagged = [row for row in live if row[index] >= ALERT_PROBABILITY]
                hits = sum(row[2] for row in flagged)
                self.stdout.write(
                    f"{version} live Brier score: {brier:.4f}. "
                    f"At or above {ALERT_PROBABILITY:.0%}: {hits}/{len(flagged)} hit."
                )


def finished_matches(cutoff):
    return Match.objects.filter(
        status=Match.Status.FINISHED,
        provider_status="FT",
        kickoff__gte=cutoff,
    ).prefetch_related(
        Prefetch(
            "statistics",
            queryset=MatchTeamStatistics.objects.filter(
                is_final=True, corners__isnull=False
            ),
            to_attr="final_corner_counts",
        ),
        Prefetch(
            "analysis_snapshots",
            queryset=MatchAnalysisSnapshot.objects.filter(
                kind__in=PREDICTION_KINDS,
                captured_at__lt=F("match__kickoff"),
            ),
            to_attr="predictions",
        ),
        Prefetch(
            "live_samples",
            queryset=LiveMatchSample.objects.filter(
                elapsed_minute__range=(
                    TARGET_MINUTE - MINUTE_TOLERANCE,
                    TARGET_MINUTE + MINUTE_TOLERANCE,
                ),
            ).only(
                "match_id",
                "elapsed_minute",
                "captured_at",
                "forecasts",
                "shadow_forecasts",
            ),
            to_attr="comparison_samples",
        ),
    )


def paired_forecast(samples, side):
    for sample in samples:
        first = sample.forecasts.get(side)
        second = sample.shadow_forecasts.get(side)
        if not first or not second:
            continue
        if first["threshold"] == second["threshold"] == CORNER_THRESHOLD and (
            first["corners"] == second["corners"] < CORNER_THRESHOLD
        ):
            return first["probability"], second["probability"]
    return None
