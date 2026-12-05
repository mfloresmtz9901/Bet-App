from datetime import UTC
from datetime import datetime
from datetime import timedelta
from decimal import Decimal
from http import HTTPStatus

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from bet_app.apps.core_data.models import Competition
from bet_app.apps.core_data.models import Country
from bet_app.apps.core_data.models import Team
from bet_app.apps.matches.models import Match
from bet_app.apps.matches.models import MatchAnalysisSnapshot
from bet_app.apps.matches.models import MatchTeamStatistics


@pytest.mark.django_db
def test_matchday_keeps_prediction_and_records_actuals(monkeypatch, admin_client):
    now = datetime(2026, 12, 5, 20, tzinfo=UTC)
    monkeypatch.setattr(timezone, "now", lambda: now)
    monkeypatch.setenv("API_FOOTBALL_KEY", "test-key")
    country = Country.objects.create(code="ES", name="Spain", deactivate=False)
    competition = Competition.objects.create(
        remote_id=140, name="La Liga", country=country, active=True
    )
    season = competition.seasons.create(year=2026, current=True)
    home = Team.objects.create(remote_id=10, name="Home")
    away = Team.objects.create(remote_id=20, name="Away")
    teams = {"season": season, "home_team": home, "away_team": away}
    previous = Match.objects.create(
        remote_id=100,
        kickoff=now - timedelta(days=1),
        status=Match.Status.FINISHED,
        **teams,
    )
    previous.statistics.create(side="home", corners=0, is_final=True)
    previous.statistics.create(side="away", corners=7, is_final=True)
    match = Match.objects.create(
        remote_id=101, kickoff=now + timedelta(hours=1), **teams
    )
    already_live = Match.objects.create(
        remote_id=102,
        kickoff=now - timedelta(hours=1),
        status=Match.Status.LIVE,
        **teams,
    )
    collector = "bet_app.apps.matches.management.commands.collect_football_statistics"
    monkeypatch.setattr(f"{collector}.import_fixtures", lambda *args, **kwargs: (0, []))

    def collect_statistics(api_key, fixture):
        actuals = {"home": 0, "away": 3 if fixture.status == Match.Status.LIVE else 8}
        for side, corners in actuals.items():
            MatchTeamStatistics.objects.update_or_create(
                match=fixture,
                side=side,
                defaults={
                    "corners": corners,
                    "is_final": fixture.status == Match.Status.FINISHED,
                },
            )
        return {side: {"corners": corners} for side, corners in actuals.items()}

    monkeypatch.setattr(f"{collector}.import_statistics", collect_statistics)
    call_command("analyze_football_matchday")
    prediction = match.analysis_snapshots.get(
        kind=MatchAnalysisSnapshot.Kind.PREDICTION
    )
    assert prediction.home_expected_corners == Decimal("0.00")
    assert prediction.away_expected_corners == Decimal("7.00")
    assert prediction.home_corners is None
    assert already_live.analysis_snapshots.get().home_expected_corners is None

    previous.statistics.update(corners=12)
    call_command("analyze_football_matchday")
    assert match.analysis_snapshots.count() == 1
    now += timedelta(hours=2)
    match.status = Match.Status.LIVE
    match.save(update_fields=["status"])
    call_command("analyze_football_matchday")
    live = match.analysis_snapshots.get(kind=MatchAnalysisSnapshot.Kind.OBSERVATION)
    assert (live.home_corners, live.away_corners) == (0, 3)
    assert live.away_expected_corners == prediction.away_expected_corners

    match.status = Match.Status.FINISHED
    match.save(update_fields=["status"])
    call_command("analyze_football_matchday")
    call_command("analyze_football_matchday")
    final = match.analysis_snapshots.get(match_status=Match.Status.FINISHED)
    assert (final.home_corners, final.away_corners) == (0, 8)
    assert final.away_expected_corners == Decimal("7.00")
    assert set(match.analysis_snapshots.all()) == {prediction, live, final}

    detail = admin_client.get(
        reverse("admin:matches_matchanalysissnapshot_change", args=[final.pk])
    )
    assert detail.status_code == HTTPStatus.OK
    displayed = detail.context["original"]
    assert (
        displayed.match_id,
        displayed.away_expected_corners,
        displayed.away_corners,
    ) == (match.pk, final.away_expected_corners, final.away_corners)
