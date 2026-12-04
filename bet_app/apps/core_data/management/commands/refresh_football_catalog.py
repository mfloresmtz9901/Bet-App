from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db import transaction
from django_celery_beat.models import CrontabSchedule
from django_celery_beat.models import PeriodicTask

from bet_app.apps.core_data.football_refresh import SCHEDULE_TIMEZONE
from bet_app.apps.core_data.football_refresh import refresh_football_catalog
from bet_app.apps.core_data.models import FootballCatalogRun
from bet_app.apps.core_data.tasks import refresh_catalog


class Command(BaseCommand):
    help = "Refresh the football catalog or install its weekly Celery Beat schedule."

    def add_arguments(self, parser):
        parser.add_argument("--install-schedule", action="store_true")

    def handle(self, *args, **options):
        if options["install_schedule"]:
            self.install_schedule()
            return
        run = refresh_football_catalog()
        if run is None:
            msg = "The football catalog refresh is already running."
            raise CommandError(msg)
        summary = f"Football catalog run {run.pk}: {run.status}. See Django admin."
        if run.status in (
            FootballCatalogRun.Status.PARTIAL,
            FootballCatalogRun.Status.FAILED,
        ):
            raise CommandError(summary)
        self.stdout.write(summary)

    @transaction.atomic
    def install_schedule(self):
        schedule, _ = CrontabSchedule.objects.get_or_create(
            minute="0",
            hour="21",
            day_of_week="1",
            day_of_month="*",
            month_of_year="*",
            timezone=SCHEDULE_TIMEZONE,
        )
        PeriodicTask.objects.update_or_create(
            name="Weekly football catalog refresh",
            defaults={
                "task": refresh_catalog.name,
                "crontab": schedule,
                "enabled": True,
                "interval": None,
                "solar": None,
                "clocked": None,
            },
        )
        self.stdout.write(f"Scheduled Mondays at 21:00 ({SCHEDULE_TIMEZONE}).")
