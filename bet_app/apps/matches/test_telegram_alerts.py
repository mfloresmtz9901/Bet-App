import json
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from io import BytesIO
from io import StringIO
from unittest.mock import Mock
from urllib.error import URLError

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from django_celery_beat.models import IntervalSchedule
from django_celery_beat.models import PeriodicTask

from bet_app.apps.core_data.models import Competition
from bet_app.apps.core_data.models import Team
from bet_app.apps.matches.management.commands.monitor_football_corners import (
    SCHEDULE_NAME,
)
from bet_app.apps.matches.management.commands.telegram_corner_alerts import (
    SCHEDULE_NAME as TELEGRAM_SCHEDULE_NAME,
)
from bet_app.apps.matches.models import CornerAlert
from bet_app.apps.matches.models import Match
from bet_app.apps.matches.models import TelegramCornerDelivery
from bet_app.apps.matches.models import TelegramYellowCardDelivery
from bet_app.apps.matches.tasks import push_telegram_corner_alerts
from bet_app.apps.matches.tasks import push_telegram_yellow_card_alerts
from bet_app.apps.matches.telegram_alerts import TelegramRejectedError
from bet_app.apps.matches.telegram_alerts import send_message

CHAT_ID = 12345
TOKEN = "12345:example-test-token"  # noqa: S105


@pytest.mark.django_db
def test_delivery_records_success_and_does_not_repeat_an_unconfirmed_send(
    monkeypatch,
    admin_client,
):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", str(CHAT_ID))
    league = Competition.objects.create(remote_id=140, name="La Liga")
    season = league.seasons.create(year=2026)
    logo = "https://media.api-sports.io/football/teams/1.png"
    home = Team.objects.create(remote_id=1, name="Home & Co", logo=logo)
    away = Team.objects.create(remote_id=2, name="Away")
    match = Match.objects.create(
        remote_id=10,
        season=season,
        home_team=home,
        away_team=away,
    )

    def create_alert(side):
        sample = match.live_samples.create(
            fixture={"goals": {"home": 0, "away": 1}},
            elapsed_minute=63,
            forecasts={side: {"corners": 4}},
        )
        return CornerAlert.objects.create(
            match=match,
            sample=sample,
            side=side,
            probability=0.8,
            threshold=5,
        )

    since = (timezone.now() - timedelta(minutes=1)).isoformat()
    first = create_alert("home")
    second = create_alert("away")
    transport = Mock(
        side_effect=[
            BytesIO(b'{"ok": true, "result": {"message_id": 9}}'),
            URLError(f"Sensitive URL contains {TOKEN}"),
        ]
    )
    monkeypatch.setattr("bet_app.apps.matches.telegram_alerts.urlopen", transport)
    assert push_telegram_corner_alerts.run(since) == {
        "sent": 1,
        "rejected": 0,
        "uncertain": 1,
    }
    assert push_telegram_corner_alerts.run(since) == {
        "sent": 0,
        "rejected": 0,
        "uncertain": 0,
    }
    sent = TelegramCornerDelivery.objects.get(alert=first)
    uncertain = TelegramCornerDelivery.objects.get(alert=second)
    assert sent.status == TelegramCornerDelivery.Status.SENT
    assert sent.message_id is not None
    assert uncertain.status == TelegramCornerDelivery.Status.UNCERTAIN
    assert TOKEN not in uncertain.error
    request = transport.call_args_list[0].args[0]
    assert request.full_url.endswith("/sendPhoto")
    assert transport.call_args_list[1].args[0].full_url.endswith("/sendMessage")
    payload = json.loads(request.data)
    assert payload["chat_id"] == CHAT_ID
    assert payload["photo"] == logo
    assert payload["parse_mode"] == "HTML"
    assert "<b>Home &amp; Co</b>: 4 tiros de esquina · Meta: 5+" in payload["caption"]
    assert "Probabilidad estimada: 80%" in payload["caption"]

    page = admin_client.get(
        reverse("admin:matches_telegramcornerdelivery_change", args=[sent.pk])
    )
    assert page.status_code == HTTPStatus.OK
    assert page.context["original"].message_id == sent.message_id


@pytest.mark.django_db
def test_telegram_discovery_and_schedule_do_not_send_messages(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", str(CHAT_ID))
    bot = {"username": "example_corner_bot"}
    chat = {"id": CHAT_ID, "type": "private"}
    updates = [{"message": {"text": "/start", "chat": chat}}]
    transport = Mock(side_effect=[bot, updates, chat, chat])
    monkeypatch.setattr(
        "bet_app.apps.matches.management.commands.telegram_corner_alerts.telegram_request",
        transport,
    )

    output = StringIO()
    call_command("telegram_corner_alerts", "--discover-chat", stdout=output)
    assert "Verified Telegram bot @example_corner_bot" in output.getvalue()
    assert f"Private chat candidate: {CHAT_ID}" in output.getvalue()
    assert not PeriodicTask.objects.exists()

    for _ in range(2):
        call_command("telegram_corner_alerts", "--install-schedule")
    schedule = PeriodicTask.objects.get()
    assert schedule.enabled
    assert schedule.task == push_telegram_corner_alerts.name
    assert [request.args[1] for request in transport.call_args_list] == [
        "getMe",
        "getUpdates",
        "getChat",
        "getChat",
    ]


def test_explicit_demo_uses_fictional_alert_data(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", str(CHAT_ID))
    send = Mock(return_value=1)
    monkeypatch.setattr(
        "bet_app.apps.matches.management.commands.telegram_corner_alerts.send_message",
        send,
    )

    call_command("telegram_corner_alerts", "--send-test")

    send.assert_called_once()
    token, chat_id, message = send.call_args.args
    assert (token, chat_id) == (TOKEN, CHAT_ID)
    assert message.startswith("<b>DEMO · Alerta de tiros de esquina")
    assert "Minuto 67 · Marcador 1-1" in message
    assert "4 tiros de esquina · Meta: 5+" in message
    assert "76%</b> al final del tiempo reglamentario" in message


def test_rejected_photo_falls_back_to_formatted_text(monkeypatch):
    image_url = "https://media.api-sports.io/football/leagues/140.png"
    request = Mock(
        side_effect=[
            TelegramRejectedError(
                "Photo rejected.", status_code=HTTPStatus.BAD_REQUEST
            ),
            {"message_id": 1},
        ]
    )
    monkeypatch.setattr(
        "bet_app.apps.matches.telegram_alerts.telegram_request", request
    )

    send_message(TOKEN, CHAT_ID, "<b>Alerta</b>", photo_url=image_url)

    assert [item.args[1] for item in request.call_args_list] == [
        "sendPhoto",
        "sendMessage",
    ]
    assert request.call_args.kwargs == {
        "chat_id": CHAT_ID,
        "text": "<b>Alerta</b>",
        "parse_mode": "HTML",
    }


@pytest.mark.django_db
def test_schedule_can_expire_at_mexico_city_midnight(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", str(CHAT_ID))
    monkeypatch.setattr(timezone, "now", lambda: datetime(2026, 12, 6, 2, tzinfo=UTC))
    telegram = Mock(return_value={"id": CHAT_ID, "type": "private"})
    monkeypatch.setattr(
        "bet_app.apps.matches.management.commands.telegram_corner_alerts.telegram_request",
        telegram,
    )
    call_command("telegram_corner_alerts", "--install-schedule", "--today-only")

    task = PeriodicTask.objects.get()
    assert task.expires == datetime(2026, 12, 6, 6, tzinfo=UTC)
    assert task.expire_seconds is None
    telegram.assert_called_once_with(TOKEN, "getChat", chat_id=CHAT_ID)


@pytest.mark.django_db
def test_v3_schedule_enables_market_polling_and_can_switch_back(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", str(CHAT_ID))
    monkeypatch.setattr(timezone, "now", lambda: datetime(2026, 12, 6, 2, tzinfo=UTC))
    monkeypatch.setattr(
        "bet_app.apps.matches.management.commands.telegram_corner_alerts.telegram_request",
        Mock(return_value={"id": CHAT_ID, "type": "private"}),
    )
    call_command("monitor_football_corners", "--install-schedule")
    call_command(
        "telegram_corner_alerts",
        "--install-schedule",
        "--today-only",
        "--alert-version",
        "v3",
    )
    delivery = PeriodicTask.objects.get(name=TELEGRAM_SCHEDULE_NAME)
    monitor = PeriodicTask.objects.get(name=SCHEDULE_NAME)
    assert json.loads(delivery.kwargs)["version"] == "v3"
    polling = json.loads(monitor.kwargs)
    assert not polling["priority_only"]
    assert polling["market_alerts"]
    assert datetime.fromisoformat(polling["market_alerts_until"]) == delivery.expires

    call_command(
        "telegram_corner_alerts",
        "--install-schedule",
        "--today-only",
        "--alert-version",
        "v1",
    )
    delivery.refresh_from_db()
    monitor.refresh_from_db()
    assert json.loads(delivery.kwargs)["version"] == "v1"
    assert json.loads(monitor.kwargs) == {"priority_only": False}


@pytest.mark.django_db
def test_yellow_card_demo_and_schedule_are_independent(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", str(CHAT_ID))
    monkeypatch.setattr(timezone, "now", lambda: datetime(2026, 12, 6, 2, tzinfo=UTC))
    sender = Mock(return_value=1)
    command = "bet_app.apps.matches.management.commands.telegram_yellow_card_alerts"
    monkeypatch.setattr(f"{command}.send_message", sender)
    monkeypatch.setattr(
        f"{command}.telegram_request",
        Mock(return_value={"id": CHAT_ID, "type": "private"}),
    )
    interval = IntervalSchedule.objects.create(every=1, period=IntervalSchedule.MINUTES)
    corner = PeriodicTask.objects.create(
        name=TELEGRAM_SCHEDULE_NAME,
        task=push_telegram_corner_alerts.name,
        interval=interval,
    )
    call_command("telegram_yellow_card_alerts", "--install-schedule")
    sender.assert_not_called()
    yellow_cards = PeriodicTask.objects.get(task=push_telegram_yellow_card_alerts.name)
    assert yellow_cards.expires == datetime(2026, 12, 6, 6, tzinfo=UTC)
    corner.refresh_from_db()
    assert corner.enabled
    assert corner.kwargs == "{}"

    call_command("telegram_yellow_card_alerts", "--send-test")
    sender.assert_called_once()
    assert sender.call_args.args[2].startswith("<b>DEMO · Tarjetas amarillas")
    assert not TelegramYellowCardDelivery.objects.exists()


def test_forum_routes_are_distinct_and_preserved_on_photo_fallback(monkeypatch):
    group = -1001234567890
    corner_topic, card_topic = 2, 3
    monkeypatch.setenv("TELEGRAM_GROUP_CHAT_ID", str(group))
    monkeypatch.setenv("TELEGRAM_CORNERS_TOPIC_ID", str(corner_topic))
    monkeypatch.setenv("TELEGRAM_YELLOW_CARDS_TOPIC_ID", str(card_topic))
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    chat = {"type": "supergroup", "is_forum": True, "id": group}
    request = Mock(
        side_effect=[
            chat,
            {"message_id": 1},
            {"message_id": 2},
            TelegramRejectedError(
                "Photo rejected.", status_code=HTTPStatus.BAD_REQUEST
            ),
            {"message_id": 3},
        ]
    )
    monkeypatch.setattr(
        "bet_app.apps.matches.telegram_alerts.telegram_request", request
    )
    monkeypatch.setattr(
        "bet_app.apps.matches.management.commands.telegram_yellow_card_alerts.telegram_request",
        request,
    )
    monkeypatch.setattr(
        "bet_app.apps.matches.management.commands.telegram_corner_alerts.telegram_request",
        request,
    )

    call_command("telegram_yellow_card_alerts", "--send-test")
    call_command("telegram_corner_alerts", "--send-test")
    send_message(
        TOKEN,
        group,
        "caption",
        photo_url="https://example.com/logo.png",
        message_thread_id=corner_topic,
    )

    assert [
        item.kwargs.get("message_thread_id") for item in request.call_args_list
    ] == [
        None,
        card_topic,
        corner_topic,
        corner_topic,
        corner_topic,
    ]
