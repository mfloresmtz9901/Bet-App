import os
from datetime import datetime
from datetime import time
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db.models import Count
from django.db.models import Q
from django.utils import timezone

from bet_app.apps.core_data.models import Competition
from bet_app.apps.core_data.models import CompetitionSeason
from bet_app.apps.matches.fixture_import import import_fixtures
from bet_app.apps.matches.fixture_refresh import SCHEDULE_TIMEZONE
from bet_app.apps.matches.models import Match
from bet_app.apps.matches.statistics_import import import_statistics

HISTORY_DAYS = 15
TEAM_COUNT = 2


class Command(BaseCommand):
    help = "Backfill 15 completed Mexico City dates or sample today's matches."

    def add_arguments(self, parser):
        parser.add_argument(
            "--today", action="store_true", help="Use today's Mexico City date."
        )
        parser.add_argument(
            "--limit", type=int, help="Maximum statistics requests per run."
        )

    def handle(self, *args, today, limit, **options):
        if limit is not None and limit <= 0:
            msg = "--limit must be positive."
            raise CommandError(msg)
        api_key = os.environ.get("API_FOOTBALL_KEY", "").strip()
        if not api_key:
            msg = "Set API_FOOTBALL_KEY before collecting football statistics."
            raise CommandError(msg)

        local_timezone = ZoneInfo(SCHEDULE_TIMEZONE)
        local_date = timezone.localdate(timezone=local_timezone)
        date_from = local_date if today else local_date - timedelta(days=HISTORY_DAYS)
        date_to = local_date if today else local_date - timedelta(days=1)
        self.stdout.write(
            f"Collecting fixtures for {date_from} through {date_to} "
            f"({SCHEDULE_TIMEZONE})."
        )

        enabled = Competition.objects.enabled_for_import()
        seasons = CompetitionSeason.objects.filter(competition__in=enabled)
        if today:
            seasons = seasons.filter(current=True)
        else:
            # A season starting last year can still cover dates early this year.
            seasons = seasons.filter(year__range=(date_from.year - 1, date_to.year))

        fixture_failures = self.refresh_fixtures(api_key, seasons, date_from, date_to)
        start = datetime.combine(date_from, time.min, tzinfo=local_timezone)
        end = datetime.combine(
            date_to + timedelta(days=1), time.min, tzinfo=local_timezone
        )
        matches = self.select_matches(seasons, start, end, today)
        statistics_failures = self.collect_statistics(api_key, matches, limit)
        if fixture_failures or statistics_failures:
            msg = "Collection had errors. Review the reported fixtures or seasons."
            raise CommandError(msg)

    def refresh_fixtures(self, api_key, seasons, date_from, date_to):
        failures = 0
        for season in seasons.select_related("competition").order_by(
            "competition_id", "year"
        ):
            try:
                count, issues = import_fixtures(
                    api_key,
                    season,
                    date_from,
                    date_to,
                    fixture_timezone=SCHEDULE_TIMEZONE,
                )
            except CommandError as exc:
                count, issues = 0, [str(exc)]
            self.stdout.write(f"{season}: synced {count} fixtures.")
            for issue in issues:
                self.stderr.write(f"{season}: {issue}")
            failures += bool(issues)
        return failures

    def select_matches(self, seasons, start, end, today):
        statuses = (
            (Match.Status.LIVE, Match.Status.FINISHED)
            if today
            else (Match.Status.FINISHED,)
        )
        matches = Match.objects.filter(
            season__in=seasons.exclude(fixture_statistics_available=False),
            kickoff__gte=start,
            kickoff__lt=end,
            status__in=statuses,
        ).select_related("home_team", "away_team")
        # Prioritize live matches on a matchday. A final match with both corner
        # totals already stored only needs to be sampled again manually.
        return (
            matches.annotate(
                corner_sides=Count(
                    "statistics",
                    filter=Q(
                        statistics__corners__isnull=False, statistics__is_final=True
                    ),
                ),
            )
            .exclude(status=Match.Status.FINISHED, corner_sides=TEAM_COUNT)
            .order_by("-status", "-kickoff", "remote_id")
        )

    def collect_statistics(self, api_key, matches, limit):
        attempted = available = failed = 0
        for match in matches[:limit].iterator():
            attempted += 1
            try:
                updates = import_statistics(api_key, match)
            except CommandError as exc:
                failed += 1
                self.stderr.write(f"Fixture {match.remote_id}: {exc}")
                continue

            available += bool(updates)
            corner_sides = sum(
                values["corners"] is not None for values in updates.values()
            )
            self.stdout.write(
                f"Fixture {match.remote_id}: corner counts for {corner_sides}/2 teams."
            )

        self.stdout.write(
            f"Requests: {attempted}. With data: {available}. Failed: {failed}."
        )
        return failed
