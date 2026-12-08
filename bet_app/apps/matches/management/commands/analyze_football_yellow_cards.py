from datetime import timedelta
from statistics import mean

from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db import transaction
from django.utils import timezone
from django_celery_beat.models import IntervalSchedule
from django_celery_beat.models import PeriodicTask

from bet_app.apps.matches.models import LiveMatchSample
from bet_app.apps.matches.models import Match
from bet_app.apps.matches.tasks import monitor_yellow_cards
from bet_app.apps.matches.yellow_card_regimes import V3_START
from bet_app.apps.matches.yellow_card_replay import compare_regimes
from bet_app.apps.matches.yellow_cards import ANCHOR_MINUTE
from bet_app.apps.matches.yellow_cards import LAST_ALERT_MINUTE
from bet_app.apps.matches.yellow_cards import alert_target
from bet_app.apps.matches.yellow_cards import estimate_yellow_cards
from bet_app.apps.matches.yellow_cards import final_yellow_card_totals
from bet_app.apps.matches.yellow_cards import league_card_baseline

SCHEDULE_NAME = "Football live yellow card analysis"


class Command(BaseCommand):
    help = "Analyze live yellow cards, replay recent fixtures, or schedule monitoring."

    def add_arguments(self, parser):
        action = parser.add_mutually_exclusive_group()
        action.add_argument("--install-schedule", action="store_true")
        action.add_argument("--replay-days", type=int)
        action.add_argument("--compare-regimes-days", type=int)

    def handle(self, *args, install_schedule, replay_days, **options):
        if install_schedule:
            self.install_schedule()
            return
        compare_days = options["compare_regimes_days"]
        if compare_days is not None:
            if compare_days <= 0:
                msg = "--compare-regimes-days must be positive."
                raise CommandError(msg)
            sampled = LiveMatchSample.objects.filter(
                elapsed_minute__range=(V3_START, LAST_ALERT_MINUTE),
            )
            matches = final_yellow_card_totals(
                Match.objects.filter(
                    kickoff__gte=timezone.now() - timedelta(days=compare_days),
                    pk__in=sampled.values("match_id"),
                ),
            ).select_related("home_team", "away_team")
            self.stdout.write(f"Finished fixtures with final totals: {len(matches)}.")
            compare_regimes(matches, self.stdout)
            return
        if replay_days is not None:
            if replay_days <= 0:
                msg = "--replay-days must be positive."
                raise CommandError(msg)
            self.replay(replay_days)
            return
        result = monitor_yellow_cards.run()
        self.stdout.write(
            f"Recorded {result['forecasts']} forecasts and {result['alerts']} alerts."
        )

    @transaction.atomic
    def install_schedule(self):
        interval, _ = IntervalSchedule.objects.get_or_create(
            every=1, period=IntervalSchedule.MINUTES
        )
        PeriodicTask.objects.update_or_create(
            name=SCHEDULE_NAME,
            defaults={
                "task": monitor_yellow_cards.name,
                "interval": interval,
                "crontab": None,
                "solar": None,
                "clocked": None,
                "expire_seconds": 60,
                "enabled": True,
            },
        )
        self.stdout.write("Scheduled live yellow-card analysis every minute.")

    def replay(self, days):
        live_minutes = (ANCHOR_MINUTE, LAST_ALERT_MINUTE)
        sampled = LiveMatchSample.objects.filter(elapsed_minute__range=live_minutes)
        matches = final_yellow_card_totals(
            Match.objects.filter(
                kickoff__gte=timezone.now() - timedelta(days=days),
                pk__in=sampled.values("match_id"),
            )
        ).select_related("home_team", "away_team")
        errors = []
        alerts = hits = forecasted = 0
        for match in matches:
            baseline = league_card_baseline(match)
            estimates = {}
            first_target = None
            for sample in match.live_samples.filter(
                elapsed_minute__range=live_minutes
            ).order_by("captured_at", "pk"):
                forecast = estimate_yellow_cards(sample, baseline=baseline)
                if not forecast:
                    continue
                for target, chance in forecast["probabilities"].items():
                    estimates.setdefault(int(target), chance)
                if first_target is None:
                    first_target = alert_target(forecast["probabilities"])
            forecasted += bool(estimates)
            errors.extend(
                (chance - (match.total_cards >= target)) ** 2
                for target, chance in estimates.items()
            )
            if first_target is not None:
                alerts += 1
                hits += match.total_cards >= first_target

        self.stdout.write(
            f"Finished fixtures with final totals: {len(matches)}. "
            f"Fixtures with forecasts: {forecasted}. Alerts: {alerts}. Hits: {hits}."
        )
        if errors:
            self.stdout.write(
                f"First forecast per fixture and target: {len(errors)}. "
                f"Brier score: {mean(errors):.4f}."
            )
