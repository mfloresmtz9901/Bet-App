import json
from datetime import date
from datetime import datetime
from datetime import time
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db import transaction
from django.utils import timezone
from django_celery_beat.models import ClockedSchedule
from django_celery_beat.models import PeriodicTask

from bet_app.apps.matches.alert_results import daily_alert_report
from bet_app.apps.matches.fixture_refresh import SCHEDULE_TIMEZONE
from bet_app.apps.matches.tasks import report_daily_telegram_alerts


class Command(BaseCommand):
    help = "Score Telegram alerts for one Mexico City date or schedule its report."

    def add_arguments(self, parser):
        parser.add_argument(
            "--date", dest="day", type=date.fromisoformat, required=True
        )
        parser.add_argument("--schedule", action="store_true")

    def handle(self, *args, day, schedule, **options):
        if not schedule:
            self.stdout.write(json.dumps(daily_alert_report(day), indent=2))
            return
        scheduled_for = datetime.combine(
            day + timedelta(days=1),
            time(0, 10),
            tzinfo=ZoneInfo(SCHEDULE_TIMEZONE),
        )
        if scheduled_for <= timezone.now():
            msg = "That report time has passed. Run the report without --schedule."
            raise CommandError(msg)
        self.install(day, scheduled_for)
        self.stdout.write(
            f"Scheduled the {day} report for {scheduled_for.isoformat()}."
        )

    @transaction.atomic
    def install(self, day, scheduled_for):
        clocked, _ = ClockedSchedule.objects.get_or_create(clocked_time=scheduled_for)
        PeriodicTask.objects.update_or_create(
            name=f"Telegram alert results {day}",
            defaults={
                "task": report_daily_telegram_alerts.name,
                "clocked": clocked,
                "one_off": True,
                "enabled": True,
                "kwargs": json.dumps({"day": day.isoformat()}),
            },
        )
