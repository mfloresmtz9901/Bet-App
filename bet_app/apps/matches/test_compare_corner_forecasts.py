from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from bet_app.apps.core_data.models import Competition
from bet_app.apps.core_data.models import Team
from bet_app.apps.matches.models import Match
from bet_app.apps.matches.models import MatchAnalysisSnapshot


@pytest.mark.django_db
def test_corner_comparison_scores_only_paired_regulation_forecasts(monkeypatch):
    now = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: now)
    league = Competition.objects.create(remote_id=140, name="League")
    season = league.seasons.create(year=now.year)
    home = Team.objects.create(remote_id=1, name="Home")
    away = Team.objects.create(remote_id=2, name="Away")
    for fixture_id, provider_status in ((10, "FT"), (11, "AET")):
        kickoff = now + timedelta(hours=1)
        match = Match.objects.create(
            remote_id=fixture_id,
            season=season,
            home_team=home,
            away_team=away,
            kickoff=kickoff,
            status=Match.Status.FINISHED,
            provider_status=provider_status,
        )
        match.statistics.create(side="home", corners=5, is_final=True)
        match.statistics.create(side="away", corners=0, is_final=True)
        for kind, estimate in [
            (MatchAnalysisSnapshot.Kind.PREDICTION, 3),
            (MatchAnalysisSnapshot.Kind.PREDICTION_V2, 5),
        ]:
            match.analysis_snapshots.create(
                kind=kind,
                match_status=Match.Status.SCHEDULED,
                home_expected_corners=estimate,
            )
        for minute, probability in [(58, 0.2), (60, 0.4), (63, 0.9)]:
            state = {"threshold": 5, "corners": 4}
            match.live_samples.create(
                fixture={},
                elapsed_minute=minute,
                forecasts={"home": {**state, "probability": probability}},
                shadow_forecasts={"home": {**state, "probability": 0.8}},
            )

    report = StringIO()
    call_command("compare_corner_forecasts", stdout=report)
    output = report.getvalue()
    assert "Finished regulation fixtures checked: 1." in output
    assert "Paired pre-match team estimates: 1." in output
    assert "Paired live team forecasts near minute 60: 1." in output
    assert "v1 pre-match mean absolute error: 2.000" in output
    assert "v2 pre-match mean absolute error: 0.000" in output
    assert "v1 live Brier score: 0.3600" in output
    assert "v2 live Brier score: 0.0400" in output
