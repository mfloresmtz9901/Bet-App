from datetime import UTC
from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from io import StringIO
from unittest.mock import Mock

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from django_celery_beat.models import PeriodicTask

from bet_app.apps.matches.models import Match
from bet_app.apps.matches.models import TelegramYellowCardDelivery
from bet_app.apps.matches.models import YellowCardAlert
from bet_app.apps.matches.models import YellowCardForecast
from bet_app.apps.matches.tasks import monitor_yellow_cards
from bet_app.apps.matches.tasks import push_telegram_yellow_card_alerts
from bet_app.apps.matches.test_live_corner_monitor import create_fixture_with_history
from bet_app.apps.matches.test_telegram_alerts import CHAT_ID
from bet_app.apps.matches.test_telegram_alerts import TOKEN


@pytest.fixture
def yellow_card_match():
    kickoff = datetime(2026, 12, 6, 15, tzinfo=UTC)
    match = create_fixture_with_history(kickoff)
    for days_ago in range(1, 6):
        earlier = Match.objects.create(
            remote_id=200 + days_ago,
            season=match.season,
            kickoff=kickoff - timedelta(days=days_ago),
            home_team=match.home_team,
            away_team=match.away_team,
            status=Match.Status.FINISHED,
            provider_status="FT",
        )
        earlier.statistics.create(side="home", yellow_cards=2, is_final=True)
        earlier.statistics.create(side="away", yellow_cards=3, is_final=True)
    return match


def card_sample(match, minute, cards, monkeypatch):
    captured_at = match.kickoff + timedelta(minutes=minute + 15)
    monkeypatch.setattr(timezone, "now", lambda: captured_at)
    return match.live_samples.create(
        elapsed_minute=minute,
        fixture={"fixture": {"status": {"short": "2H"}}},
        team_statistics=[
            {
                "team": {"id": team.remote_id},
                "statistics": [{"type": "Yellow Cards", "value": count}],
            }
            for team, count in zip(
                (match.home_team, match.away_team), cards, strict=True
            )
        ],
    )


@pytest.mark.django_db
def test_yellow_card_burst_creates_one_dynamic_alert(
    yellow_card_match, monkeypatch, admin_client
):
    match = yellow_card_match
    card_sample(match, 60, (0, 0), monkeypatch)
    card_sample(match, 62, (0, 0), monkeypatch)
    sample = card_sample(match, 70, (1, 1), monkeypatch)

    assert monitor_yellow_cards.run() == {"forecasts": 1, "alerts": 1}
    forecast = YellowCardForecast.objects.get()
    alert = YellowCardAlert.objects.get()
    assert alert.forecast == forecast
    assert (forecast.sample, forecast.quiet_minute, forecast.quiet_cards) == (
        sample,
        60,
        0,
    )
    assert (forecast.burst_start_minute, forecast.burst_cards) == (60, 2)
    assert forecast.league_expected_total == pytest.approx(5)
    assert forecast.baseline_fixture_ids == [201, 202, 203, 204, 205]
    assert set(forecast.probabilities) == {"3", "4", "5"}
    assert (alert.match, alert.target) == (match, 4)
    assert alert.probability == forecast.probabilities["4"]
    assert monitor_yellow_cards.run() == {"forecasts": 0, "alerts": 0}
    card_sample(match, 71, (1, 1), monkeypatch)
    assert monitor_yellow_cards.run() == {"forecasts": 1, "alerts": 0}

    response = admin_client.get(
        reverse("admin:matches_yellowcardalert_change", args=[alert.pk])
    )
    assert response.status_code == HTTPStatus.OK
    assert response.context["original"].target == alert.target
    assert response.context["original"].forecast.sample_id == sample.pk

    match.status = Match.Status.FINISHED
    match.provider_status = "FT"
    match.save(update_fields=["status", "provider_status"])
    for side in ("home", "away"):
        match.statistics.create(side=side, yellow_cards=2, is_final=True)
    output = StringIO()
    call_command("analyze_football_yellow_cards", "--replay-days", "1", stdout=output)
    assert "Fixtures with forecasts: 1. Alerts: 1. Hits: 1." in output.getvalue()
    assert YellowCardAlert.objects.count() == 1


@pytest.mark.django_db
def test_yellow_card_monitor_requires_two_reported_counts_and_fresh_sample(
    yellow_card_match, monkeypatch
):
    match = yellow_card_match
    card_sample(match, 60, (0, 0), monkeypatch)
    card_sample(match, 62, (0, 0), monkeypatch)
    card_sample(match, 69, (2, None), monkeypatch)
    assert monitor_yellow_cards.run() == {"forecasts": 0, "alerts": 0}
    latest = card_sample(match, 70, (1, 1), monkeypatch)
    monkeypatch.setattr(
        timezone, "now", lambda: latest.captured_at + timedelta(minutes=6)
    )
    assert monitor_yellow_cards.run() == {"forecasts": 0, "alerts": 0}


@pytest.mark.django_db
def test_yellow_card_schedule_is_independent_and_idempotent():
    for _ in range(2):
        call_command("analyze_football_yellow_cards", "--install-schedule")
    task = PeriodicTask.objects.get()
    assert task.enabled
    assert task.task == monitor_yellow_cards.name
    assert task.interval.every == 1


@pytest.mark.django_db
def test_fresh_yellow_card_alert_is_sent_once(
    yellow_card_match, monkeypatch, admin_client
):
    match = yellow_card_match
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", str(CHAT_ID))
    transport = Mock(return_value=31)
    monkeypatch.setattr("bet_app.apps.matches.telegram_alerts.send_message", transport)
    card_sample(match, 60, (0, 0), monkeypatch)
    sample = card_sample(match, 70, (1, 1), monkeypatch)
    assert monitor_yellow_cards.run()["alerts"] == 1

    since = (sample.captured_at - timedelta(minutes=1)).isoformat()
    after_alert = (sample.captured_at + timedelta(seconds=1)).isoformat()
    assert push_telegram_yellow_card_alerts.run(after_alert)["sent"] == 0
    closed = card_sample(match, 71, (2, 2), monkeypatch)
    assert push_telegram_yellow_card_alerts.run(since)["sent"] == 0
    closed.delete()

    assert push_telegram_yellow_card_alerts.run(since)["sent"] == 1
    assert push_telegram_yellow_card_alerts.run(since)["sent"] == 0
    transport.assert_called_once()
    _, chat_id, message = transport.call_args.args
    assert chat_id == CHAT_ID
    assert "<b>4+ amarillas totales</b>" in message
    assert "Amarillas en la señal: 2 · 2 en 10 min" in message

    delivery = TelegramYellowCardDelivery.objects.select_related("alert").get()
    assert delivery.status == delivery.Status.SENT
    response = admin_client.get(
        reverse("admin:matches_telegramyellowcarddelivery_change", args=[delivery.pk])
    )
    assert response.status_code == HTTPStatus.OK
    assert response.context["original"].alert_id == delivery.alert_id


@pytest.mark.django_db
def test_live_v3_can_alert_before_minute_60(yellow_card_match, monkeypatch):
    match = yellow_card_match
    card_sample(match, 48, (0, 0), monkeypatch)
    sample = card_sample(match, 54, (1, 1), monkeypatch)

    assert monitor_yellow_cards.run() == {"forecasts": 1, "alerts": 1}
    alert = YellowCardAlert.objects.get(match=match)
    assert alert.forecast.sample == sample
    assert alert.forecast.version == YellowCardForecast.Version.V3
