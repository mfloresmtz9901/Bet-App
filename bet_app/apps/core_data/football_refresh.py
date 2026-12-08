import os
from datetime import date
from zoneinfo import ZoneInfo

from django.core.management.base import CommandError
from django.db import connection
from django.utils import timezone

from .api_football import TransientProviderError
from .api_football import fetch
from .football_catalog import sync_international_club_cup
from .football_catalog import sync_leagues
from .football_catalog import sync_teams
from .models import INTERNATIONAL_CLUB_CUP_IDS
from .models import Competition
from .models import Country
from .models import FootballCatalogRun

SCHEDULE_TIMEZONE = "America/Mexico_City"
# Namespace the PostgreSQL advisory lock to this workflow.
LOCK_ID = 0x424554434154


def refresh_football_catalog():
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [LOCK_ID])
        if not cursor.fetchone()[0]:
            return None
        try:
            return record_refresh()
        finally:
            cursor.execute("SELECT pg_advisory_unlock(%s)", [LOCK_ID])


def record_refresh():
    run = FootballCatalogRun.objects.create()
    try:
        refresh_competitions(run.results)
    except Exception as exc:
        run.results.append(
            {
                "stage": "workflow",
                "outcome": "failed",
                "failed_at": timezone.now().isoformat(),
                "error": str(exc)
                if isinstance(exc, CommandError)
                else type(exc).__name__,
            }
        )
        raise
    finally:
        outcomes = {result["outcome"] for result in run.results}
        if "failed" in outcomes:
            run.status = (
                FootballCatalogRun.Status.PARTIAL
                if "succeeded" in outcomes
                else FootballCatalogRun.Status.FAILED
            )
        else:
            run.status = FootballCatalogRun.Status.SUCCEEDED
        run.finished_at = timezone.now()
        run.save(update_fields=["status", "finished_at", "results"])
    return run


def refresh_competitions(results):
    api_key = os.environ.get("API_FOOTBALL_KEY", "").strip()
    if not api_key:
        msg = "Set API_FOOTBALL_KEY before refreshing the football catalog."
        raise CommandError(msg)
    today = timezone.localdate(timezone=ZoneInfo(SCHEDULE_TIMEZONE))

    for country in Country.objects.filter(deactivate=False).order_by("code"):
        refresh_catalog_scope(api_key, today, results, country=country)

    international_cup_ids = (
        Competition.objects.enabled_for_import()
        .filter(country__isnull=True, remote_id__in=INTERNATIONAL_CLUB_CUP_IDS)
        .order_by("remote_id")
        .values_list("remote_id", flat=True)
    )
    for league_id in international_cup_ids:
        refresh_catalog_scope(api_key, today, results, league_id=league_id)


def refresh_catalog_scope(api_key, today, results, *, country=None, league_id=None):
    if country is None:
        catalog = {"stage": "catalog", "league_id": league_id}
        filters = {"id": league_id}
    else:
        catalog = {"stage": "catalog", "country": country.code}
        filters = {"code": country.code}

    try:
        leagues = fetch(api_key, "leagues", **filters)
        if country is None:
            leagues = sync_international_club_cup(league_id, leagues)
    except CommandError as exc:
        results.append(failure_result(catalog, exc))
        return
    if not leagues:
        error = CommandError("Provider returned an empty competition list.")
        results.append(failure_result(catalog, error))
        return
    if country is not None:
        sync_leagues(country, leagues)
    results.append({**catalog, "outcome": "succeeded", "competitions": len(leagues)})

    enabled = Competition.objects.enabled_for_import().filter(country=country)
    selected = enabled.in_bulk(
        [item["league"]["id"] for item in leagues], field_name="remote_id"
    )
    for item in leagues:
        competition = selected.get(item["league"]["id"])
        if competition is not None:
            refresh_seasons(api_key, competition, item["seasons"], today, results)


def select_seasons(provider_seasons, today):
    current = {season["year"] for season in provider_seasons if season["current"]}
    upcoming = []
    for season in provider_seasons:
        year = season["year"]
        if year in current or year <= max(current, default=today.year - 1):
            continue
        start = season.get("start")
        if start and date.fromisoformat(start) <= today:
            continue
        upcoming.append(year)
    return current, min(upcoming, default=None)


def refresh_seasons(api_key, competition, provider_seasons, today, results):
    current, upcoming = select_seasons(provider_seasons, today)
    future_years = {
        season["year"]
        for season in provider_seasons
        if season.get("start") and date.fromisoformat(season["start"]) > today
    }
    if upcoming is not None:
        future_years.add(upcoming)
    league_result = {
        "stage": "teams",
        "league_id": competition.remote_id,
        "competition": competition.name,
    }
    years = current | ({upcoming} if upcoming is not None else set())
    if not years:
        results.append(
            {**league_result, "outcome": "pending", "reason": "No eligible season."}
        )
    for season in competition.seasons.filter(year__in=years).order_by("year"):
        target = {**league_result, "season": season.year}
        try:
            teams = fetch(
                api_key, "teams", league=competition.remote_id, season=season.year
            )
        except CommandError as exc:
            results.append(failure_result(target, exc))
            continue
        if not teams:
            if season.year in future_years:
                results.append(
                    {**target, "outcome": "pending", "reason": "Teams not published."}
                )
            else:
                error = CommandError("Provider returned an empty current team list.")
                results.append(failure_result(target, error))
            continue
        count, missing_venues = sync_teams(season, teams)
        results.append(
            {
                **target,
                "outcome": "succeeded",
                "teams": count,
                "missing_venues": missing_venues,
            }
        )


def failure_result(target, error):
    return {
        **target,
        "outcome": "failed",
        "failed_at": timezone.now().isoformat(),
        "error": str(error),
        "retryable": isinstance(error, TransientProviderError),
    }
