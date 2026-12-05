from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db import transaction
from django_celery_beat.models import CrontabSchedule
from django_celery_beat.models import PeriodicTask

from bet_app.apps.matches.fixture_refresh import SCHEDULE_TIMEZONE
from bet_app.apps.matches.fixture_refresh import refresh_fixtures
from bet_app.apps.matches.models import FixtureImportRun
from bet_app.apps.matches.tasks import refresh_daily_fixtures


class Command(BaseCommand):
    help = "Refresh current fixtures or install the daily Celery Beat schedule."

    def add_arguments(self, parser):
        parser.add_argument("--install-schedule", action="store_true")

    def handle(self, *args, **options):
        if options["install_schedule"]:
            self.install_schedule()
            return
        run = refresh_fixtures()
        if run is None:
            msg = "The daily fixture refresh is already running."
            raise CommandError(msg)
        summary = f"Fixture import run {run.pk}: {run.status}. See Django admin."
        if run.status != FixtureImportRun.Status.SUCCEEDED:
            raise CommandError(summary)
        self.stdout.write(summary)

    @transaction.atomic
    def install_schedule(self):
        schedule, _ = CrontabSchedule.objects.get_or_create(
            minute="0",
            hour="23",
            day_of_week="*",
            day_of_month="*",
            month_of_year="*",
            timezone=SCHEDULE_TIMEZONE,
        )
        PeriodicTask.objects.update_or_create(
            name="Daily football fixture refresh",
            defaults={
                "task": refresh_daily_fixtures.name,
                "crontab": schedule,
                "enabled": True,
                "interval": None,
                "solar": None,
                "clocked": None,
            },
        )
        self.stdout.write(f"Scheduled daily at 23:00 ({SCHEDULE_TIMEZONE}).")
