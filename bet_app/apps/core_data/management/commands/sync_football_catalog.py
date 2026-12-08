import os

from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db import transaction

from bet_app.apps.core_data.api_football import fetch
from bet_app.apps.core_data.football_catalog import sync_international_club_cup
from bet_app.apps.core_data.football_catalog import sync_leagues
from bet_app.apps.core_data.models import UEFA_CLUB_CUP_IDS
from bet_app.apps.core_data.models import Country


class Command(BaseCommand):
    help = "Sync API-Football countries, domestic leagues, or UEFA club cups."

    def add_arguments(self, parser):
        parser.add_argument("catalog", choices=("countries", "leagues", "uefa"))

    def handle(self, *args, **options):
        api_key = os.environ.get("API_FOOTBALL_KEY", "").strip()
        if not api_key:
            msg = "Set API_FOOTBALL_KEY before syncing the football catalog."
            raise CommandError(msg)

        if options["catalog"] == "countries":
            countries = fetch(api_key, "countries")
            skipped = self.sync_countries(countries)
            self.stdout.write(
                f"Synced {len(countries) - skipped} countries. "
                f"Skipped {skipped} entries without a country code."
            )
            return

        if options["catalog"] == "uefa":
            for league_id in UEFA_CLUB_CUP_IDS:
                cups = sync_international_club_cup(
                    league_id, fetch(api_key, "leagues", id=league_id)
                )
                self.stdout.write(f"{league_id}: synced {cups[0]['league']['name']}.")
            return

        for country in Country.objects.filter(deactivate=False).order_by("code"):
            leagues = fetch(api_key, "leagues", code=country.code)
            sync_leagues(country, leagues)
            self.stdout.write(f"{country.code}: synced {len(leagues)} competitions.")

    @transaction.atomic
    def sync_countries(self, countries):
        skipped = 0
        for item in countries:
            code = item.get("code")
            if not code:
                skipped += 1
                continue
            Country.objects.update_or_create(
                code=code,
                defaults={"name": item["name"], "flag": item.get("flag") or ""},
            )
        return skipped
