import os

from django.core.management.base import BaseCommand
from django.core.management.base import CommandError

from bet_app.apps.core_data.api_football import fetch
from bet_app.apps.core_data.football_catalog import sync_teams
from bet_app.apps.core_data.models import Competition
from bet_app.apps.core_data.models import CompetitionSeason


class Command(BaseCommand):
    help = "Sync one enabled league or import teams for enabled seasons without teams."

    def add_arguments(self, parser):
        target = parser.add_mutually_exclusive_group(required=True)
        target.add_argument(
            "league_id", nargs="?", type=int, help="API-Football league ID."
        )
        target.add_argument(
            "--missing",
            action="store_true",
            help="Import enabled competitions whose selected seasons have no teams.",
        )
        parser.add_argument("--season", type=int, help="Season start year.")

    def handle(self, *args, league_id, season, missing, **options):
        competitions = Competition.objects.enabled_for_import()
        if missing:
            self.import_missing(competitions.order_by("remote_id"), season)
            return

        competition = competitions.filter(remote_id=league_id).first()
        if competition is None:
            msg = f"No enabled competition with API-Football ID {league_id}."
            raise CommandError(msg)
        self.import_season(self.select_season(competition, season))

    def import_missing(self, competitions, season_year):
        imported = skipped = failed = 0
        for competition in competitions:
            try:
                season = self.select_season(competition, season_year)
                if season.participations.exists():
                    skipped += 1
                    self.stdout.write(
                        f"League {competition.remote_id}, season {season.year}: "
                        "skipped because teams are already linked."
                    )
                    continue
                self.import_season(season)
            except CommandError as exc:
                failed += 1
                self.stderr.write(f"League {competition.remote_id}: {exc}")
            else:
                imported += 1

        summary = f"Imported {imported}, skipped {skipped}, failed {failed} seasons."
        if failed:
            raise CommandError(summary)
        self.stdout.write(summary)

    def select_season(self, competition, season):
        league_id = competition.remote_id
        seasons = competition.seasons
        try:
            return (
                seasons.get(year=season)
                if season is not None
                else seasons.get(current=True)
            )
        except CompetitionSeason.DoesNotExist as exc:
            requested = season if season is not None else "current"
            msg = f"No {requested} season for league {league_id}. Check the catalog."
            raise CommandError(msg) from exc
        except CompetitionSeason.MultipleObjectsReturned as exc:
            msg = f"League {league_id} has multiple current seasons. Specify --season."
            raise CommandError(msg) from exc

    def import_season(self, selected_season):
        league_id = selected_season.competition.remote_id
        api_key = os.environ.get("API_FOOTBALL_KEY", "").strip()
        if not api_key:
            msg = "Set API_FOOTBALL_KEY before syncing football teams."
            raise CommandError(msg)

        teams = fetch(api_key, "teams", league=league_id, season=selected_season.year)
        if not teams:
            msg = (
                f"No teams returned for league {league_id}, "
                f"season {selected_season.year}."
            )
            raise CommandError(msg)

        team_count, missing_venues = sync_teams(selected_season, teams)
        self.stdout.write(
            f"League {league_id}, season {selected_season.year}: "
            f"synced {team_count} teams and participations. "
            f"Missing venue data for {missing_venues} teams."
        )
