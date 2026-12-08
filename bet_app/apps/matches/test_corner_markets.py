import json
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from unittest.mock import Mock

import pytest
from django.core.management.base import CommandError
from django.urls import reverse
from django.utils import timezone
from django_celery_beat.models import IntervalSchedule
from django_celery_beat.models import PeriodicTask

from bet_app.apps.matches.corner_forecast import probability_of_at_least
from bet_app.apps.matches.live_match_monitor import monitor_live_corners
from bet_app.apps.matches.models import CornerAlert
from bet_app.apps.matches.models import LiveCornerMarketSnapshot
from bet_app.apps.matches.models import TelegramCornerDelivery
from bet_app.apps.matches.tasks import CORNER_DELIVERY_SCHEDULE_NAME
from bet_app.apps.matches.tasks import monitor_corner_alerts
from bet_app.apps.matches.tasks import push_telegram_corner_alerts
from bet_app.apps.matches.tasks import push_telegram_market_corner_alert
from bet_app.apps.matches.test_live_corner_monitor import create_fixture_with_history
from bet_app.apps.matches.test_telegram_alerts import CHAT_ID
from bet_app.apps.matches.test_telegram_alerts import TOKEN


def market(market_id, line, odds="2.25", *, suspended=False, main=None):
    return {
        "id": market_id,
        "values": [
            {
                "value": "Over",
                "handicap": line,
                "odd": odds,
                "main": main,
                "suspended": suspended,
            }
        ],
    }


@pytest.fixture
def live_corner_quotes(monkeypatch, settings):
    kickoff = datetime(2026, 12, 6, 14, tzinfo=UTC)
    now = kickoff - timedelta(minutes=5)
    monkeypatch.setattr(timezone, "now", lambda: now)
    monkeypatch.setenv("API_FOOTBALL_KEY", "test-key")
    settings.CORNER_MARKET_SHADOW_ENABLED = True
    match = create_fixture_with_history(kickoff)
    now = kickoff + timedelta(minutes=26)
    fixture_id = match.remote_id
    odds = [
        market(169, "9.5"),
        market(176, "1.5", suspended=True),
        market(37, "7.5", odds="2.00", main=True),
        market(37, "7.5", odds="9.00", main=False),
        market(189, "6.5"),
        market(20, "9"),
        market(37, "8.25"),
    ]
    payload = {
        "fixture": {"id": fixture_id, "status": {"elapsed": 26}},
        "status": {"blocked": False, "finished": False, "stopped": False},
        "update": now.isoformat(),
        "odds": odds,
    }

    def fetch(api_key, endpoint, **filters):
        assert api_key == "test-key"
        if endpoint == "fixtures":
            return [
                {
                    "fixture": {
                        "id": fixture_id,
                        "status": {"short": "1H", "elapsed": 26},
                    },
                    "statistics": [
                        {
                            "team": {"id": team.remote_id},
                            "statistics": [{"type": "Corner Kicks", "value": count}],
                        }
                        for team, count in ((match.home_team, 5), (match.away_team, 0))
                    ],
                    "events": [],
                    "lineups": [{"team": {"id": match.home_team.remote_id}}],
                    "players": [],
                }
            ]
        assert endpoint == "odds/live"
        assert filters == {"fixture": fixture_id, "request_timeout": 5}
        return [payload]

    monkeypatch.setattr("bet_app.apps.matches.live_match_monitor.fetch", fetch)
    return match, payload, now, fetch


@pytest.mark.django_db
def test_shadow_scores_exact_team_and_match_lines(live_corner_quotes, admin_client):
    match, _, now, _ = live_corner_quotes
    assert monitor_live_corners()["errors"] == []
    snapshot = LiveCornerMarketSnapshot.objects.get()
    assert snapshot.quote_status == LiveCornerMarketSnapshot.QuoteStatus.AVAILABLE
    assert (snapshot.sample.match_id, snapshot.provider_updated_at) == (match.pk, now)
    home, away, total = snapshot.quotes
    assert (home["scope"], home["line"], home["required_corners"]) == ("home", "9.5", 5)
    assert home["probability"] == pytest.approx(
        probability_of_at_least(
            5, snapshot.sample.forecasts["home"]["expected_remaining"]
        )
    )
    assert (away["scope"], away["suspended"]) == ("away", True)
    assert (total["scope"], total["line"], total["decimal_odds"]) == ("match", "7.5", 2)
    assert total["expected_remaining"] == pytest.approx(
        sum(side["expected_remaining"] for side in snapshot.sample.forecasts.values())
    )
    assert snapshot.candidate == total
    assert {
        (forecast["scope"], forecast["line"]) for forecast in snapshot.offset_forecasts
    } == {
        ("home", "6.5"),
        ("home", "7.5"),
        ("away", "1.5"),
        ("away", "2.5"),
        ("match", "6.5"),
        ("match", "7.5"),
    }
    assert not CornerAlert.objects.filter(match=match, side="home").exists()

    response = admin_client.get(
        reverse("admin:matches_livecornermarketsnapshot_change", args=[snapshot.pk])
    )
    assert response.status_code == HTTPStatus.OK
    assert b"Match over 7.5" in response.content


@pytest.mark.django_db
def test_shadow_rejects_unusable_quotes(live_corner_quotes, monkeypatch):
    match, payload, now, fetch = live_corner_quotes
    fixture_id = match.remote_id
    for change, expected in (
        ({"update": (now - timedelta(minutes=2)).isoformat()}, "stale"),
        ({"status": {"blocked": True}}, "blocked"),
        ({"fixture": {"id": fixture_id, "status": {"elapsed": 24}}}, "out_of_sync"),
        ({"odds": []}, "no_markets"),
    ):
        original = payload.copy()
        payload.update(change)
        monitor_live_corners()
        latest = LiveCornerMarketSnapshot.objects.latest("pk")
        assert latest.quote_status == expected
        assert not latest.candidate
        payload.update(original)

    def fetch_with_odds_failure(api_key, endpoint, **filters):
        if endpoint == "odds/live":
            msg = "Provider rejected the odds request."
            raise CommandError(msg)
        return fetch(api_key, endpoint, **filters)

    monkeypatch.setattr(
        "bet_app.apps.matches.live_match_monitor.fetch", fetch_with_odds_failure
    )
    result = monitor_live_corners()
    assert result["samples"] == 1
    assert result["errors"] == [
        f"Fixture {fixture_id}: Provider rejected the odds request."
    ]
    latest = LiveCornerMarketSnapshot.objects.latest("pk")
    assert latest.quote_status == LiveCornerMarketSnapshot.QuoteStatus.UNAVAILABLE
    assert latest.offset_forecasts
    assert not latest.candidate


@pytest.mark.django_db
def test_v3_delivers_one_fresh_alert_and_ignores_v1(live_corner_quotes, monkeypatch):
    match, payload, now, _ = live_corner_quotes
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", str(CHAT_ID))
    send = Mock(return_value=1)
    monkeypatch.setattr("bet_app.apps.matches.telegram_alerts.send_message", send)

    for _ in range(2):
        monitor_live_corners(publish_market_alerts=True)
    alert = CornerAlert.objects.get(match=match, version=CornerAlert.Version.V3)
    assert alert.side == CornerAlert.Scope.MATCH
    assert alert.threshold == 8  # noqa: PLR2004
    CornerAlert.objects.create(
        match=match, sample=alert.sample, side="away", threshold=5, probability=0.8
    )

    since = (now - timedelta(minutes=1)).isoformat()
    payload["status"]["blocked"] = True
    monitor_live_corners(publish_market_alerts=True)
    assert push_telegram_corner_alerts.run(since, "v3")["sent"] == 0
    payload["status"]["blocked"] = False
    monitor_live_corners(publish_market_alerts=True)
    monkeypatch.setattr(timezone, "now", lambda: now + timedelta(seconds=91))
    assert push_telegram_corner_alerts.run(since, "v3")["sent"] == 0
    monkeypatch.setattr(timezone, "now", lambda: now)
    assert push_telegram_corner_alerts.run(since, "v3")["sent"] == 1
    assert push_telegram_corner_alerts.run(since, "v3")["sent"] == 0
    send.assert_called_once()
    message = send.call_args.args[2]
    assert "Total del partido</b> · Más de 7.5" in message
    assert "Cuota API-Football: 2" in message
    assert TelegramCornerDelivery.objects.get().alert == alert


@pytest.mark.django_db
def test_v3_queues_on_commit_before_the_quote_expires(
    live_corner_quotes, monkeypatch, django_capture_on_commit_callbacks
):
    _, payload, now, _ = live_corner_quotes
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", str(CHAT_ID))
    quote_time = now - timedelta(seconds=73)
    payload["update"] = quote_time.isoformat()
    since = (now - timedelta(minutes=1)).isoformat()
    interval = IntervalSchedule.objects.create(every=1, period=IntervalSchedule.MINUTES)
    schedule = PeriodicTask.objects.create(
        name=CORNER_DELIVERY_SCHEDULE_NAME,
        task=push_telegram_corner_alerts.name,
        kwargs=json.dumps({"since": since, "version": "v3"}),
        interval=interval,
    )
    enqueue = Mock()
    monkeypatch.setattr(push_telegram_market_corner_alert, "apply_async", enqueue)
    send = Mock(return_value=1)
    monkeypatch.setattr("bet_app.apps.matches.telegram_alerts.send_message", send)

    with django_capture_on_commit_callbacks(execute=True):
        monitor_corner_alerts.run(market_alerts=True)
        monitor_corner_alerts.run(market_alerts=True)
        enqueue.assert_not_called()
    alert = CornerAlert.objects.get(version=CornerAlert.Version.V3)
    enqueue.assert_called_once_with(
        args=(alert.pk,), expires=quote_time + timedelta(seconds=90), retry=False
    )

    monkeypatch.setattr(timezone, "now", lambda: now + timedelta(seconds=60))
    assert push_telegram_corner_alerts.run(since, "v3")["sent"] == 0
    monkeypatch.setattr(timezone, "now", lambda: now + timedelta(seconds=1))
    schedule.enabled = False
    schedule.save(update_fields=["enabled"])
    assert push_telegram_market_corner_alert.run(alert.pk) == {"status": "inactive"}
    schedule.enabled = True
    schedule.save(update_fields=["enabled"])
    assert push_telegram_market_corner_alert.run(alert.pk)["sent"] == 1
    assert push_telegram_corner_alerts.run(since, "v3")["sent"] == 0
    send.assert_called_once()
