from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from bet_app.apps.core_data.models import Competition

from .models import KickoffAlert
from .models import Match

KICKOFF_ALERT_WINDOW = timedelta(minutes=30)


@transaction.atomic
def create_kickoff_alerts(league_id=None):
    now = timezone.now()
    enabled = Competition.objects.enabled_for_import()
    if league_id is not None:
        enabled = enabled.filter(remote_id=league_id)
    matches = (
        Match.objects.filter(
            season__competition__in=enabled,
            status=Match.Status.SCHEDULED,
            kickoff__gt=now,
            kickoff__lte=now + KICKOFF_ALERT_WINDOW,
            kickoff_alert__isnull=True,
        )
        .select_for_update(of=("self",))
        .order_by("remote_id")
    )
    created_count = 0
    for match in matches:
        _, created = KickoffAlert.objects.get_or_create(
            match=match,
            defaults={"kickoff": match.kickoff},
        )
        created_count += int(created)
    return created_count
