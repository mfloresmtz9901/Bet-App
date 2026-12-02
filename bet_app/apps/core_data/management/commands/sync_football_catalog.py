import json
import os
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request
from urllib.request import urlopen

from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db import transaction

from bet_app.apps.core_data.models import Competition
from bet_app.apps.core_data.models import CompetitionSeason
from bet_app.apps.core_data.models import Country

API_URL = "https://v3.football.api-sports.io"


class Command(BaseCommand):
    help = "Sync API-Football countries or discover leagues in enabled countries."

    def add_arguments(self, parser):
        parser.add_argument("catalog", choices=("countries", "leagues"))

    def handle(self, *args, **options):
        api_key = os.environ.get("API_FOOTBALL_KEY", "").strip()
        if not api_key:
            msg = "Set API_FOOTBALL_KEY before syncing the football catalog."
            raise CommandError(msg)

        if options["catalog"] == "countries":
            countries = self.fetch(api_key, "countries")
            skipped = self.sync_countries(countries)
            self.stdout.write(
                f"Synced {len(countries) - skipped} countries. "
                f"Skipped {skipped} entries without a country code."
            )
            return

        for country in Country.objects.filter(deactivate=False).order_by("code"):
            leagues = self.fetch(api_key, "leagues", code=country.code)
            self.sync_leagues(country, leagues)
            self.stdout.write(f"{country.code}: synced {len(leagues)} competitions.")

    def fetch(self, api_key, endpoint, **filters):
        url = f"{API_URL}/{endpoint}"
        if filters:
            url = f"{url}?{urlencode(filters)}"
        request = Request(url, headers={"x-apisports-key": api_key})  # noqa: S310
        try:
            with urlopen(request, timeout=30) as response:  # noqa: S310
                payload = json.load(response)
        except (URLError, TimeoutError, ValueError) as exc:
            msg = f"Could not read API-Football /{endpoint}: {type(exc).__name__}."
            raise CommandError(msg) from exc

        if payload.get("errors") or not isinstance(payload.get("response"), list):
            msg = f"API-Football rejected /{endpoint} or returned an invalid response."
            raise CommandError(msg)
        if payload.get("paging", {}).get("total", 1) > 1:
            msg = f"API-Football returned multiple pages for /{endpoint}."
            raise CommandError(msg)
        return payload["response"]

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

    @transaction.atomic
    def sync_leagues(self, country, leagues):
        for item in leagues:
            league = item["league"]
            competition, _ = Competition.objects.update_or_create(
                remote_id=league["id"],
                defaults={
                    "name": league["name"],
                    "country": country,
                    "type": league["type"],
                    "logo": league.get("logo") or "",
                },
            )
            for season in item["seasons"]:
                fixture_coverage = (season.get("coverage") or {}).get("fixtures") or {}
                CompetitionSeason.objects.update_or_create(
                    competition=competition,
                    year=season["year"],
                    defaults={
                        "current": season["current"],
                        "fixture_statistics_available": fixture_coverage.get(
                            "statistics_fixtures"
                        ),
                    },
                )
