from datetime import UTC
from datetime import date
from datetime import datetime

import pytest
from django.core.management import call_command
from django.utils import timezone
from django_celery_beat.models import PeriodicTask

from bet_app.apps.core_data.models import Competition
from bet_app.apps.core_data.models import Team
from bet_app.apps.matches.alert_results import daily_alert_report
from bet_app.apps.matches.models import CornerAlert
from bet_app.apps.matches.models import Match
from bet_app.apps.matches.models import TelegramCornerDelivery
from bet_app.apps.matches.models import TelegramYellowCardDelivery
from bet_app.apps.matches.models import YellowCardAlert
from bet_app.apps.matches.models import YellowCardForecast


@pytest.mark.django_db
def test_reports_delivered_alerts_and_keeps_unsettled_targets_pending(monkeypatch):
    chat_id = 12345
    monkeypatch.setenv("TELEGRAM_CHAT_ID", str(chat_id))
    now = datetime(2026, 12, 9, 1, tzinfo=UTC)
    monkeypatch.setattr(timezone, "now", lambda: now)
    day = date(2026, 12, 8)
    league = Competition.objects.create(remote_id=140, name="League")
    match = Match.objects.create(
        remote_id=10,
        season=league.seasons.create(year=2026),
        home_team=Team.objects.create(remote_id=1, name="Home"),
        away_team=Team.objects.create(remote_id=2, name="Away"),
        status=Match.Status.FINISHED,
        provider_status="FT",
    )
    match.statistics.create(side="home", corners=5, yellow_cards=2, is_final=True)
    match.statistics.create(side="away", yellow_cards=1, is_final=True)
    sample = match.live_samples.create(fixture={})
    for side in (
        CornerAlert.Scope.HOME,
        CornerAlert.Scope.MATCH,
        CornerAlert.Scope.AWAY,
    ):
        alert = CornerAlert.objects.create(
            match=match,
            sample=sample,
            side=side,
            threshold=5,
            probability=0.75,
        )
        if side != CornerAlert.Scope.AWAY:
            TelegramCornerDelivery.objects.create(
                alert=alert,
                chat_id=chat_id,
                status=TelegramCornerDelivery.Status.SENT,
            )
    forecast = YellowCardForecast.objects.create(
        sample=sample,
        current_cards=2,
        quiet_minute=49,
        quiet_cards=0,
        burst_start_minute=49,
        burst_cards=2,
        league_expected_total=4,
        expected_remaining=2.0,
    )
    card_alert = YellowCardAlert.objects.create(
        match=match, forecast=forecast, target=4
    )
    TelegramYellowCardDelivery.objects.create(
        alert=card_alert,
        chat_id=chat_id,
        status=TelegramYellowCardDelivery.Status.SENT,
    )
    report = daily_alert_report(day)
    assert report["corners"] == {
        "generated": 3,
        "delivered": 2,
        "hits": 1,
        "misses": 0,
        "pending": 1,
        "hit_rate": 1.0,
    }
    assert report["yellow_cards"] == {
        "generated": 1,
        "delivered": 1,
        "hits": 0,
        "misses": 1,
        "pending": 0,
        "hit_rate": 0.0,
    }

    call_command("report_telegram_alerts", "--date", day.isoformat(), "--schedule")
    task = PeriodicTask.objects.get()
    assert task.one_off
    assert task.clocked.clocked_time == datetime(2026, 12, 9, 6, 10, tzinfo=UTC)
