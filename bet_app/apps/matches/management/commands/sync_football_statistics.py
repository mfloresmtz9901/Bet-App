import os

from django.core.management.base import BaseCommand
from django.core.management.base import CommandError

from bet_app.apps.matches.models import Match
from bet_app.apps.matches.models import MatchTeamStatistics
from bet_app.apps.matches.statistics_import import import_statistics


class Command(BaseCommand):
    help = "Import API-Football statistics for one stored fixture."

    def add_arguments(self, parser):
        parser.add_argument("fixture_id", type=int, help="API-Football fixture ID.")

    def handle(self, *args, fixture_id, **options):
        try:
            match = Match.objects.select_related("home_team", "away_team").get(
                remote_id=fixture_id,
            )
        except Match.DoesNotExist as exc:
            msg = (
                f"Fixture {fixture_id} has not been imported. Import its fixture first."
            )
            raise CommandError(msg) from exc

        api_key = os.environ.get("API_FOOTBALL_KEY", "").strip()
        if not api_key:
            msg = "Set API_FOOTBALL_KEY before syncing football statistics."
            raise CommandError(msg)

        updates = import_statistics(api_key, match)
        if not updates:
            self.stdout.write(f"Fixture {fixture_id}: no statistics available.")
            return

        self.stdout.write(
            f"Fixture {fixture_id}: updated statistics for {len(updates)} teams."
        )
        for side in MatchTeamStatistics.Side.values:
            if side not in updates:
                self.stdout.write(
                    f"Fixture {fixture_id}: no statistics for the {side} team."
                )
