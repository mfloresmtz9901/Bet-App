import json

from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db import transaction
from django_celery_beat.models import CrontabSchedule
from django_celery_beat.models import PeriodicTask

from bet_app.apps.core_data.models import Competition
from bet_app.apps.matches.fixture_refresh import SCHEDULE_TIMEZONE
from bet_app.apps.matches.kickoff_alerts import create_kickoff_alerts
from bet_app.apps.matches.tasks import monitor_kickoffs


class Command(BaseCommand):
    help = "Generate admin kickoff alerts or install the three-minute schedule."

    def add_arguments(self, parser):
        scope = parser.add_mutually_exclusive_group(required=True)
        scope.add_argument(
            "league_id",
            nargs="?",
            type=int,
            help="API-Football league ID.",
        )
        scope.add_argument(
            "--all-active",
            action="store_true",
            help="Monitor all enabled competitions.",
        )
        parser.add_argument("--install-schedule", action="store_true")

    def handle(self, *args, league_id, install_schedule, **options):
        if (
            league_id is not None
            and not Competition.objects.enabled_for_import()
            .filter(remote_id=league_id)
            .exists()
        ):
            msg = f"No enabled competition with API-Football ID {league_id}."
            raise CommandError(msg)
        if install_schedule:
            self.install_schedule(league_id)
            return
        count = create_kickoff_alerts(league_id)
        scope = (
            f"league {league_id}" if league_id is not None else "all enabled leagues"
        )
        self.stdout.write(f"Created {count} kickoff alerts for {scope}.")

    @transaction.atomic
    def install_schedule(self, league_id):
        schedule, _ = CrontabSchedule.objects.get_or_create(
            minute="*/3",
            hour="*",
            day_of_week="*",
            day_of_month="*",
            month_of_year="*",
            timezone=SCHEDULE_TIMEZONE,
        )
        PeriodicTask.objects.update_or_create(
            name="Football kickoff alert pilot",
            defaults={
                "task": monitor_kickoffs.name,
                "kwargs": json.dumps(
                    {"league_id": league_id} if league_id is not None else {}
                ),
                "crontab": schedule,
                "enabled": True,
                "interval": None,
                "solar": None,
                "clocked": None,
            },
        )
        scope = (
            f"league {league_id}" if league_id is not None else "all enabled leagues"
        )
        self.stdout.write(f"Scheduled kickoff checks every three minutes for {scope}.")
