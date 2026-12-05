import json

from django.core.management.base import BaseCommand
from django.db import transaction
from django_celery_beat.models import CrontabSchedule
from django_celery_beat.models import PeriodicTask

from bet_app.apps.matches.fixture_refresh import SCHEDULE_TIMEZONE
from bet_app.apps.matches.live_match_monitor import monitor_live_corners
from bet_app.apps.matches.tasks import monitor_corner_alerts

SCHEDULE_NAME = "Football live corner alert pilot"
PRIORITY_SCHEDULE_NAME = "Football high-probability corner checks"


class Command(BaseCommand):
    help = "Poll live fixtures for corner alerts or install adaptive schedules."

    def add_arguments(self, parser):
        parser.add_argument("--install-schedule", action="store_true")

    def handle(self, *args, install_schedule, **options):
        if install_schedule:
            self.install_schedule()
            self.stdout.write(
                "Scheduled three-minute corner checks and one-minute priority checks."
            )
            return

        result = monitor_live_corners()
        for error in result["errors"]:
            self.stderr.write(error)
        if result["unknown_fixtures"]:
            self.stderr.write(
                f"Live fixture IDs missing locally: {result['unknown_fixtures']}. "
                "Refresh fixtures with analyze_football_matchday."
            )
        self.stdout.write(
            f"Saved {result['samples']} live samples "
            f"and created {result['alerts']} alerts."
        )

    @transaction.atomic
    def install_schedule(self):
        self.save_schedule(SCHEDULE_NAME, "*/3", priority_only=False)
        self.save_schedule(PRIORITY_SCHEDULE_NAME, "1-59/3,2-59/3", priority_only=True)

    def save_schedule(self, name, minute, *, priority_only):
        schedule, _ = CrontabSchedule.objects.get_or_create(
            minute=minute,
            hour="*",
            day_of_week="*",
            day_of_month="*",
            month_of_year="*",
            timezone=SCHEDULE_TIMEZONE,
        )
        PeriodicTask.objects.update_or_create(
            name=name,
            defaults={
                "task": monitor_corner_alerts.name,
                "kwargs": json.dumps({"priority_only": priority_only}),
                "crontab": schedule,
                "enabled": True,
                "expire_seconds": 60,
                "interval": None,
                "solar": None,
                "clocked": None,
            },
        )
