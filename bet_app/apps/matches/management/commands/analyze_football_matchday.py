from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.utils import timezone

from bet_app.apps.matches.matchday_analysis import record_matchday_analysis


class Command(BaseCommand):
    help = "Refresh today's football data and save corner predictions and observations."

    def handle(self, *args, **options):
        started_at = timezone.now()
        call_command(
            "collect_football_statistics",
            today=True,
            stdout=self.stdout,
            stderr=self.stderr,
        )
        predictions, observations = record_matchday_analysis(started_at)
        self.stdout.write(
            f"Saved {predictions} new predictions and {observations} observations."
        )
