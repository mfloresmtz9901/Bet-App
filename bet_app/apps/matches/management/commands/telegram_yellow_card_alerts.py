import json
from datetime import datetime
from datetime import time
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db import transaction
from django.utils import timezone
from django_celery_beat.models import IntervalSchedule
from django_celery_beat.models import PeriodicTask

from bet_app.apps.matches.fixture_refresh import SCHEDULE_TIMEZONE
from bet_app.apps.matches.tasks import push_telegram_yellow_card_alerts
from bet_app.apps.matches.telegram_alerts import alert_destination
from bet_app.apps.matches.telegram_alerts import bot_token
from bet_app.apps.matches.telegram_alerts import demo_yellow_card_message
from bet_app.apps.matches.telegram_alerts import send_message
from bet_app.apps.matches.telegram_alerts import telegram_request

SCHEDULE_NAME = "Telegram yellow card alert delivery"


class Command(BaseCommand):
    help = "Send a yellow-card demo or schedule Telegram delivery."

    def add_arguments(self, parser):
        action = parser.add_mutually_exclusive_group(required=True)
        action.add_argument("--send-test", action="store_true")
        action.add_argument("--install-schedule", action="store_true")
        parser.add_argument("--continuous", action="store_true")

    def handle(self, *args, send_test, continuous, **options):
        if send_test and continuous:
            msg = "--continuous requires --install-schedule."
            raise CommandError(msg)
        token = bot_token()
        chat_id, topic = alert_destination("TELEGRAM_YELLOW_CARDS_TOPIC_ID")
        chat = telegram_request(token, "getChat", chat_id=chat_id)
        expected_type = "supergroup" if topic else "private"
        if (
            chat.get("type") != expected_type
            or chat.get("id") != chat_id
            or (topic and not chat.get("is_forum"))
        ):
            msg = "Telegram did not confirm the configured destination."
            raise CommandError(msg)
        if send_test:
            message_id = send_message(
                token, chat_id, demo_yellow_card_message(), **topic
            )
            self.stdout.write(
                f"Telegram confirmed yellow-card test message {message_id}."
            )
            return

        mexico_city = ZoneInfo(SCHEDULE_TIMEZONE)
        tomorrow = timezone.localdate(timezone=mexico_city) + timedelta(days=1)
        expires = (
            None
            if continuous
            else datetime.combine(tomorrow, time.min, tzinfo=mexico_city)
        )
        self.install_schedule(expires)
        summary = (
            "Enabled continuous yellow-card delivery."
            if expires is None
            else f"Enabled yellow-card delivery until {expires.isoformat()}."
        )
        self.stdout.write(summary)

    @transaction.atomic
    def install_schedule(self, expires):
        interval, _ = IntervalSchedule.objects.get_or_create(
            every=1, period=IntervalSchedule.MINUTES
        )
        PeriodicTask.objects.update_or_create(
            name=SCHEDULE_NAME,
            defaults={
                "task": push_telegram_yellow_card_alerts.name,
                "interval": interval,
                "crontab": None,
                "solar": None,
                "clocked": None,
                "enabled": True,
                "expires": expires,
                "expire_seconds": 60 if expires is None else None,
                "kwargs": json.dumps({"since": timezone.now().isoformat()}),
            },
        )
