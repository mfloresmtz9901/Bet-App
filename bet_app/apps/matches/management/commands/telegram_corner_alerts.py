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
from bet_app.apps.matches.management.commands import monitor_football_corners
from bet_app.apps.matches.models import CornerAlert
from bet_app.apps.matches.tasks import CORNER_DELIVERY_SCHEDULE_NAME
from bet_app.apps.matches.tasks import push_telegram_corner_alerts
from bet_app.apps.matches.telegram_alerts import alert_destination
from bet_app.apps.matches.telegram_alerts import bot_token
from bet_app.apps.matches.telegram_alerts import demo_corner_message
from bet_app.apps.matches.telegram_alerts import demo_market_message
from bet_app.apps.matches.telegram_alerts import send_message
from bet_app.apps.matches.telegram_alerts import telegram_request

SCHEDULE_NAME = CORNER_DELIVERY_SCHEDULE_NAME


class Command(BaseCommand):
    help = "Discover a Telegram chat, send a test, or enable corner alert delivery."

    def add_arguments(self, parser):
        action = parser.add_mutually_exclusive_group(required=True)
        action.add_argument("--discover-chat", action="store_true")
        action.add_argument("--send-test", action="store_true")
        action.add_argument("--install-schedule", action="store_true")
        parser.add_argument(
            "--alert-version",
            choices=CornerAlert.Version.values,
            default=CornerAlert.Version.V1,
        )
        parser.add_argument(
            "--today-only",
            action="store_true",
            help="Expire the delivery schedule at midnight in Mexico City.",
        )

    def handle(
        self, *args, discover_chat, send_test, install_schedule, today_only, **options
    ):
        if today_only and not install_schedule:
            msg = "--today-only requires --install-schedule."
            raise CommandError(msg)
        token = bot_token()
        version = options["alert_version"]
        if discover_chat:
            self.discover_chat(token)
            return
        chat_id, topic = alert_destination("TELEGRAM_CORNERS_TOPIC_ID")
        if send_test:
            demo = (
                demo_market_message
                if version == CornerAlert.Version.V3
                else demo_corner_message
            )
            message_id = send_message(token, chat_id, demo(), **topic)
            self.stdout.write(f"Telegram confirmed test message {message_id}.")
            return
        chat = telegram_request(token, "getChat", chat_id=chat_id)
        expected_type = "supergroup" if topic else "private"
        if (
            chat.get("type") != expected_type
            or chat.get("id") != chat_id
            or (topic and not chat.get("is_forum"))
        ):
            msg = "Telegram did not confirm the configured destination."
            raise CommandError(msg)
        expires = None
        if today_only:
            mexico_city = ZoneInfo(SCHEDULE_TIMEZONE)
            tomorrow = timezone.localdate(timezone=mexico_city) + timedelta(days=1)
            expires = datetime.combine(tomorrow, time.min, tzinfo=mexico_city)
        self.install_schedule(expires, version)
        summary = f"Enabled Telegram delivery for new {version} corner alerts."
        if expires is not None:
            summary += f" Ends at {expires.isoformat()} ({SCHEDULE_TIMEZONE})."
        self.stdout.write(summary)

    def discover_chat(self, token):
        bot = telegram_request(token, "getMe")
        self.stdout.write(f"Verified Telegram bot @{bot['username']}.")
        updates = telegram_request(token, "getUpdates", allowed_updates=["message"])
        candidates = set()
        for update in updates:
            message = update.get("message") or {}
            chat = message.get("chat") or {}
            text = message.get("text") or ""
            if chat.get("type") == "private" and text.split(maxsplit=1)[:1] == [
                "/start"
            ]:
                candidates.add(chat["id"])
        if not candidates:
            self.stdout.write(
                "No private /start chat found. Open your bot and tap Start."
            )
        for chat_id in sorted(candidates):
            self.stdout.write(f"Private chat candidate: {chat_id}")

    @transaction.atomic
    def install_schedule(self, expires, version):
        self.configure_market_alerts(version, expires)
        interval, _ = IntervalSchedule.objects.get_or_create(
            every=1,
            period=IntervalSchedule.MINUTES,
        )
        PeriodicTask.objects.update_or_create(
            name=SCHEDULE_NAME,
            defaults={
                "task": push_telegram_corner_alerts.name,
                "interval": interval,
                "crontab": None,
                "solar": None,
                "clocked": None,
                "enabled": True,
                "expires": expires,
                "expire_seconds": 60 if expires is None else None,
                "kwargs": json.dumps(
                    {"since": timezone.now().isoformat(), "version": version}
                ),
            },
        )

    def configure_market_alerts(self, version, expires):
        polling_tasks = PeriodicTask.objects.select_for_update().filter(
            name__in=(
                monitor_football_corners.SCHEDULE_NAME,
                monitor_football_corners.PRIORITY_SCHEDULE_NAME,
            )
        )
        enabled = version == CornerAlert.Version.V3
        if (
            enabled
            and not polling_tasks.filter(
                name=monitor_football_corners.SCHEDULE_NAME, enabled=True
            ).exists()
        ):
            msg = "Enable the regular corner monitor before enabling v3 delivery."
            raise CommandError(msg)
        for task in polling_tasks:
            kwargs = json.loads(task.kwargs)
            kwargs.pop("market_alerts", None)
            kwargs.pop("market_alerts_until", None)
            if enabled:
                kwargs["market_alerts"] = True
                if expires is not None:
                    kwargs["market_alerts_until"] = expires.isoformat()
            task.kwargs = json.dumps(kwargs)
            task.save(update_fields=["kwargs"])
