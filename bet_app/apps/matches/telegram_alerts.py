import json
import os
import re
from datetime import timedelta
from html import escape
from http import HTTPStatus
from urllib.error import HTTPError
from urllib.error import URLError
from urllib.request import Request
from urllib.request import urlopen

from django.core.management.base import CommandError
from django.db.models import Exists
from django.db.models import OuterRef
from django.utils import timezone

from .corner_markets import MAX_QUOTE_AGE
from .models import CornerAlert
from .models import LiveMatchSample
from .models import Match
from .models import TelegramCornerDelivery
from .models import TelegramYellowCardDelivery
from .models import YellowCardAlert
from .models import YellowCardForecast
from .yellow_card_regimes import DELIVERY_END_MINUTE
from .yellow_card_regimes import V3_START
from .yellow_cards import is_yellow_card_sample
from .yellow_cards import team_yellow_cards

FRESH_ALERT_AGE = timedelta(minutes=5)


class TelegramRejectedError(CommandError):
    def __init__(self, message, *, status_code=None):
        super().__init__(message)
        self.status_code = status_code


class TelegramUncertainError(CommandError):
    pass


def bot_token():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        msg = "Set a valid TELEGRAM_BOT_TOKEN in the process environment."
        raise CommandError(msg)
    return token


def destination():
    try:
        chat_id = int(os.environ.get("TELEGRAM_CHAT_ID", ""))
    except ValueError:
        msg = "Set TELEGRAM_CHAT_ID to the numeric private chat ID."
        raise CommandError(msg) from None
    if not 0 < chat_id < 2**52:
        msg = "TELEGRAM_CHAT_ID must identify a private chat."
        raise CommandError(msg)
    return chat_id


def alert_destination(topic_variable):
    group = os.environ.get("TELEGRAM_GROUP_CHAT_ID", "").strip()
    topic = os.environ.get(topic_variable, "").strip()
    if not group and not topic:
        return destination(), {}
    try:
        chat_id, thread_id = int(group), int(topic)
    except ValueError:
        msg = f"Set TELEGRAM_GROUP_CHAT_ID and {topic_variable} to numeric IDs."
        raise CommandError(msg) from None
    if not -(2**52) < chat_id < 0 or thread_id <= 0:
        msg = f"Use a supergroup and a positive ID in {topic_variable}."
        raise CommandError(msg)
    return chat_id, {"message_thread_id": thread_id}


def telegram_request(token, method, **parameters):
    request = Request(
        f"https://api.telegram.org/bot{token}/{method}",
        data=json.dumps(parameters).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=10) as response:  # noqa: S310
            payload = json.load(response)
    except HTTPError as exc:
        if HTTPStatus.BAD_REQUEST <= exc.code < HTTPStatus.INTERNAL_SERVER_ERROR:
            msg = f"Telegram rejected the request (HTTP {exc.code})."
            raise TelegramRejectedError(msg, status_code=exc.code) from None
        msg = f"Telegram returned HTTP {exc.code}. The result is unconfirmed."
        raise TelegramUncertainError(msg) from None
    except (URLError, OSError, ValueError):
        msg = "Telegram did not return a usable response. The result is unconfirmed."
        raise TelegramUncertainError(msg) from None

    if isinstance(payload, dict) and payload.get("ok") is False:
        msg = "Telegram rejected the request."
        raise TelegramRejectedError(msg, status_code=payload.get("error_code"))
    if (
        not isinstance(payload, dict)
        or payload.get("ok") is not True
        or "result" not in payload
    ):
        msg = "Telegram returned an unexpected response. The result is unconfirmed."
        raise TelegramUncertainError(msg)
    return payload["result"]


def send_message(token, chat_id, text, *, photo_url=None, message_thread_id=None):
    topic = {"message_thread_id": message_thread_id} if message_thread_id else {}
    if photo_url:
        try:
            return send_photo(token, chat_id, text, photo_url, **topic)
        except TelegramRejectedError as exc:
            if exc.status_code != HTTPStatus.BAD_REQUEST:
                raise
    result = telegram_request(
        token,
        "sendMessage",
        chat_id=chat_id,
        text=text,
        parse_mode="HTML",
        **topic,
    )
    return confirmed_message_id(result)


def send_photo(token, chat_id, caption, photo_url, **topic):
    result = telegram_request(
        token,
        "sendPhoto",
        chat_id=chat_id,
        photo=photo_url,
        caption=caption,
        parse_mode="HTML",
        **topic,
    )
    return confirmed_message_id(result)


def confirmed_message_id(result):
    if isinstance(result, dict) and type(result.get("message_id")) is int:
        return result["message_id"]
    msg = "Telegram did not confirm a message ID."
    raise TelegramUncertainError(msg)


def deliver_corner_alerts(since, *, version=CornerAlert.Version.V1, alert_id=None):
    token = bot_token()
    chat_id, topic = alert_destination("TELEGRAM_CORNERS_TOPIC_ID")
    existing = TelegramCornerDelivery.objects.filter(
        alert_id=OuterRef("pk"), chat_id=chat_id
    )
    fresh_from = max(since, timezone.now() - FRESH_ALERT_AGE)
    alerts = (
        CornerAlert.objects.filter(created_at__gte=fresh_from, version=version)
        .filter(~Exists(existing))
        .select_related(
            "sample",
            "match__home_team",
            "match__away_team",
            "match__season__competition",
        )
        .order_by("created_at", "pk")
    )
    if alert_id is not None:
        alerts = alerts.filter(pk=alert_id)
    if version == CornerAlert.Version.V3:
        alerts = alerts.filter(
            sample__corner_market_snapshot__provider_updated_at__gte=(
                timezone.now() - MAX_QUOTE_AGE
            )
        ).select_related("sample__corner_market_snapshot")
    counts = {"sent": 0, "rejected": 0, "uncertain": 0}
    for alert in alerts:
        if version == CornerAlert.Version.V3 and not current_market_quote(alert):
            continue
        delivery, created = TelegramCornerDelivery.objects.get_or_create(
            alert=alert,
            chat_id=chat_id,
        )
        if not created:
            continue
        counts[
            send_recorded_alert(
                delivery,
                token,
                corner_message(alert),
                photo_url=corner_logo(alert),
                **topic,
            )
        ] += 1
    return counts


def deliver_yellow_card_alerts(since):
    token = bot_token()
    chat_id, topic = alert_destination("TELEGRAM_YELLOW_CARDS_TOPIC_ID")
    existing = TelegramYellowCardDelivery.objects.filter(
        alert_id=OuterRef("pk"), chat_id=chat_id
    )
    fresh_from = max(since, timezone.now() - FRESH_ALERT_AGE)
    alerts = (
        YellowCardAlert.objects.filter(created_at__gte=fresh_from)
        .exclude(match__status=Match.Status.FINISHED)
        .filter(~Exists(existing))
        .select_related(
            "forecast__sample",
            "match__home_team",
            "match__away_team",
            "match__season__competition",
        )
        .order_by("created_at", "pk")
    )
    counts = {"sent": 0, "rejected": 0, "uncertain": 0}
    for alert in alerts:
        if not yellow_card_target_is_open(alert):
            continue
        delivery, created = TelegramYellowCardDelivery.objects.get_or_create(
            alert=alert, chat_id=chat_id
        )
        if created:
            counts[
                send_recorded_alert(
                    delivery, token, yellow_card_message(alert), **topic
                )
            ] += 1
    return counts


def send_recorded_alert(delivery, token, message, *, photo_url=None, **topic):
    try:
        delivery.message_id = send_message(
            token, delivery.chat_id, message, photo_url=photo_url, **topic
        )
    except TelegramRejectedError as exc:
        delivery.status = delivery.Status.REJECTED
        delivery.error = str(exc)
    except TelegramUncertainError as exc:
        delivery.status = delivery.Status.UNCERTAIN
        delivery.error = str(exc)
    else:
        delivery.status = delivery.Status.SENT
    delivery.save(update_fields=["status", "message_id", "error"])
    return delivery.status


def yellow_card_target_is_open(alert):
    now = timezone.now()
    if not timedelta() <= now - alert.forecast.sample.captured_at <= FRESH_ALERT_AGE:
        return False
    latest = alert.match.live_samples.first()
    if latest is None or not is_yellow_card_sample(
        latest,
        first_minute=V3_START,
        last_minute=DELIVERY_END_MINUTE,
    ):
        return False
    if not timedelta() <= now - latest.captured_at <= FRESH_ALERT_AGE:
        return False
    counts = team_yellow_cards(latest, match=alert.match)
    return counts is not None and sum(counts) < alert.target


def yellow_card_message(alert):
    match = alert.match
    return format_yellow_card_message(
        heading=(
            "Alerta experimental · Tarjetas amarillas · "
            f"{match.season.competition.name}"
        ),
        matchup=str(match),
        forecast=alert.forecast,
        target=alert.target,
    )


def demo_yellow_card_message():
    forecast = YellowCardForecast(
        sample=LiveMatchSample(
            elapsed_minute=70, fixture={"goals": {"home": 1, "away": 1}}
        ),
        current_cards=2,
        burst_start_minute=60,
        burst_cards=2,
        probabilities={"4": 0.66},
    )
    return format_yellow_card_message(
        heading="DEMO · Tarjetas amarillas · Liga de ejemplo",
        matchup="Atlético del Valle vs Unión del Puerto",
        forecast=forecast,
        target=4,
    )


def format_yellow_card_message(*, heading, matchup, forecast, target):
    minute = forecast.sample.elapsed_minute
    score = forecast.sample.fixture.get("goals") or {}
    burst_minutes = minute - forecast.burst_start_minute
    return (
        f"<b>{escape(heading)}</b>\n{escape(matchup)}\n"
        f"Minuto de la señal {minute}{score_suffix(score)}\n"
        f"<b>{target}+ amarillas totales</b> al final del tiempo reglamentario\n"
        f"Amarillas en la señal: {forecast.current_cards} · "
        f"{forecast.burst_cards} en {burst_minutes} min\n"
        f"<b>Probabilidad estimada: {forecast.probabilities[str(target)]:.0%}</b>"
    )


def current_market_quote(alert):
    snapshot = alert.sample.corner_market_snapshot
    if (
        not timedelta()
        <= timezone.now() - snapshot.provider_updated_at
        <= MAX_QUOTE_AGE
    ):
        return False
    latest_sample = (
        alert.match.live_samples.filter(corner_market_snapshot__isnull=False)
        .select_related("corner_market_snapshot")
        .first()
    )
    if latest_sample is None:
        return False
    latest = latest_sample.corner_market_snapshot
    keys = ("scope", "line", "decimal_odds")
    return all(latest.candidate.get(key) == snapshot.candidate.get(key) for key in keys)


def corner_message(alert):
    match = alert.match
    team = corner_team(alert)
    if alert.version == CornerAlert.Version.V3:
        return format_market_message(
            heading=f"Alerta v3 · Córners · {match.season.competition.name}",
            matchup=str(match),
            scope=str(team) if team else "Total del partido",
            sample=alert.sample,
            quote=alert.sample.corner_market_snapshot.candidate,
        )
    forecast = alert.sample.forecasts[alert.side]
    return format_corner_message(
        heading=(
            f"Alerta de tiros de esquina · {match.season.competition.name}\n{match}"
        ),
        team=str(team),
        minute=alert.sample.elapsed_minute,
        score=alert.sample.fixture.get("goals") or {},
        forecast={
            "corners": forecast["corners"],
            "threshold": alert.threshold,
            "probability": alert.probability,
        },
    )


def demo_corner_message():
    return format_corner_message(
        heading="DEMO · Alerta de tiros de esquina · Liga de ejemplo\n"
        "Atlético del Valle vs Unión del Puerto",
        team="Atlético del Valle",
        minute=67,
        score={"home": 1, "away": 1},
        forecast={"corners": 4, "threshold": 5, "probability": 0.76},
    )


def demo_market_message():
    return format_market_message(
        heading="DEMO v3 · Córners · Liga de ejemplo",
        matchup="Atlético del Valle vs Unión del Puerto",
        scope="Total del partido",
        sample=LiveMatchSample(
            elapsed_minute=67, fixture={"goals": {"home": 1, "away": 1}}
        ),
        quote={
            "line": "9.5",
            "current_corners": 7,
            "required_corners": 3,
            "probability": 0.71,
            "decimal_odds": 1.95,
        },
    )


def format_market_message(*, heading, matchup, scope, sample, quote):
    missing = "Falta" if quote["required_corners"] == 1 else "Faltan"
    score = sample.fixture.get("goals") or {}
    return (
        f"<b>{escape(heading)}</b>\n{escape(matchup)}\n"
        f"Minuto {escape(str(sample.elapsed_minute))}{score_suffix(score)}\n"
        f"<b>{escape(scope)}</b> · Más de {quote['line']} "
        "córners en tiempo reglamentario\n"
        f"Córners actuales: {quote['current_corners']} · "
        f"{missing} {quote['required_corners']}\n"
        f"<b>Probabilidad estimada: {quote['probability']:.0%}</b> · "
        f"Cuota API-Football: {quote['decimal_odds']:g}"
    )


def score_suffix(score):
    if score.get("home") is not None and score.get("away") is not None:
        return f" · Marcador {escape(str(score['home']))}-{escape(str(score['away']))}"
    return ""


def format_corner_message(*, heading, team, minute, score, forecast):
    title, matchup = heading.split("\n", maxsplit=1)
    corners = forecast["corners"]
    threshold = forecast["threshold"]
    needed = max(threshold - corners, 0)
    missing = "Falta" if needed == 1 else "Faltan"
    return (
        f"<b>{escape(title)}</b>\n{escape(matchup)}\n"
        f"Minuto {escape(str(minute))}{score_suffix(score)}\n"
        f"<b>{escape(team)}</b>: {corners} tiros de esquina · Meta: {threshold}+\n"
        f"{missing} {needed} para la meta\n"
        f"<b>Probabilidad estimada: {forecast['probability']:.0%}</b> "
        "al final del tiempo reglamentario"
    )


def corner_team(alert):
    if alert.side == CornerAlert.Scope.MATCH:
        return None
    return (
        alert.match.home_team
        if alert.side == CornerAlert.Scope.HOME
        else alert.match.away_team
    )


def corner_logo(alert):
    match = alert.match
    team = corner_team(alert)
    return next(
        (
            url
            for url in (team.logo if team else "", match.season.competition.logo)
            if url.startswith("https://media.api-sports.io/")
        ),
        None,
    )
