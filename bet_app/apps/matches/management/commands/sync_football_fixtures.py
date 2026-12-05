import os
from datetime import date

from django.core.management.base import BaseCommand
from django.core.management.base import CommandError

from bet_app.apps.core_data.models import Competition
from bet_app.apps.core_data.models import CompetitionSeason
from bet_app.apps.matches.fixture_import import import_fixtures


class Command(BaseCommand):
    help = "Import API-Football fixtures and results for one league and date range."

    def add_arguments(self, parser):
        parser.add_argument("league_id", type=int, help="API-Football league ID.")
        parser.add_argument(
            "--season", type=int, required=True, help="Season start year."
        )
        parser.add_argument(
            "--from", dest="date_from", type=date.fromisoformat, required=True
        )
        parser.add_argument(
            "--to", dest="date_to", type=date.fromisoformat, required=True
        )

    def handle(self, *args, league_id, season, date_from, date_to, **options):
        if date_from > date_to:
            msg = "--from must be on or before --to."
            raise CommandError(msg)

        api_key = os.environ.get("API_FOOTBALL_KEY", "").strip()
        if not api_key:
            msg = "Set API_FOOTBALL_KEY before syncing football fixtures."
            raise CommandError(msg)

        try:
            selected_season = CompetitionSeason.objects.select_related(
                "competition"
            ).get(
                competition__in=Competition.objects.enabled_for_import(),
                competition__remote_id=league_id,
                year=season,
            )
        except CompetitionSeason.DoesNotExist as exc:
            msg = f"No enabled competition for league {league_id}, season {season}."
            raise CommandError(msg) from exc

        count, issues = import_fixtures(api_key, selected_season, date_from, date_to)
        summary = f"League {league_id}, season {season}: synced {count} fixtures."
        for issue in issues:
            self.stderr.write(issue)
        if issues:
            msg = f"{summary} Review the reported import issues."
            raise CommandError(msg)
        self.stdout.write(summary)
