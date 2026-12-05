from django.core.management.base import CommandError
from django.db import transaction

from bet_app.apps.core_data.api_football import fetch

from .models import Match
from .models import MatchTeamStatistics

STAT_FIELDS = {
    "Corner Kicks": "corners",
    "Yellow Cards": "yellow_cards",
    "Shots on Goal": "shots_on_target",
}


def import_statistics(api_key, match):
    response = fetch(api_key, "fixtures/statistics", fixture=match.remote_id)
    sides = {
        match.home_team.remote_id: MatchTeamStatistics.Side.HOME,
        match.away_team.remote_id: MatchTeamStatistics.Side.AWAY,
    }
    updates = {}
    for item in response:
        try:
            side = sides[item["team"]["id"]]
            reported = {stat["type"]: stat["value"] for stat in item["statistics"]}
        except (KeyError, TypeError) as exc:
            msg = (
                "Provider returned malformed statistics or a team outside the fixture."
            )
            raise CommandError(msg) from exc
        if side in updates:
            msg = f"Provider returned duplicate statistics for the {side} team."
            raise CommandError(msg)
        values = {field: reported.get(label) for label, field in STAT_FIELDS.items()}
        for field, value in values.items():
            if value is not None and (type(value) is not int or value < 0):
                msg = f"Provider returned an invalid {field} count for the {side} team."
                raise CommandError(msg)
        updates[side] = values

    with transaction.atomic():
        for side, values in sorted(updates.items()):
            MatchTeamStatistics.objects.update_or_create(
                match=match,
                side=side,
                defaults={**values, "is_final": match.status == Match.Status.FINISHED},
            )
    return updates
