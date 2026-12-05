from django.db import models


class Match(models.Model):
    class Status(models.TextChoices):
        SCHEDULED = "scheduled", "Scheduled"
        LIVE = "live", "Live"
        FINISHED = "finished", "Finished"
        POSTPONED = "postponed", "Postponed"
        CANCELLED = "cancelled", "Cancelled"
        ABANDONED = "abandoned", "Abandoned"
        SUSPENDED = "suspended", "Suspended"
        AWARDED = "awarded", "Awarded"

    remote_id = models.IntegerField(unique=True)
    season = models.ForeignKey(
        "core_data.CompetitionSeason",
        on_delete=models.PROTECT,
        related_name="matches",
    )
    home_team = models.ForeignKey(
        "core_data.Team",
        on_delete=models.PROTECT,
        related_name="home_matches",
    )
    away_team = models.ForeignKey(
        "core_data.Team",
        on_delete=models.PROTECT,
        related_name="away_matches",
    )
    kickoff = models.DateTimeField(null=True, blank=True, db_index=True)
    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.SCHEDULED,
    )
    provider_status = models.CharField(max_length=8, blank=True)
    rivalry_label = models.CharField(max_length=120, blank=True)
    home_goals = models.PositiveSmallIntegerField(null=True, blank=True)
    away_goals = models.PositiveSmallIntegerField(null=True, blank=True)
    home_penalties = models.PositiveSmallIntegerField(null=True, blank=True)
    away_penalties = models.PositiveSmallIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(home_team=models.F("away_team")),
                name="match_distinct_teams",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    status__in=[
                        "scheduled",
                        "live",
                        "finished",
                        "postponed",
                        "cancelled",
                        "abandoned",
                        "suspended",
                        "awarded",
                    ],
                ),
                name="match_valid_status",
            ),
        ]

    def __str__(self):
        return f"{self.home_team} vs {self.away_team}"


class MatchTeamStatistics(models.Model):
    """Latest cumulative match totals, including extra time when played.

    NULL means unavailable; zero means a reported zero. These rows are current
    snapshots, not a history of live updates or separate period totals.
    """

    class Side(models.TextChoices):
        HOME = "home", "Home"
        AWAY = "away", "Away"

    match = models.ForeignKey(
        Match,
        on_delete=models.CASCADE,
        related_name="statistics",
    )
    side = models.CharField(max_length=4, choices=Side.choices)
    corners = models.PositiveIntegerField(null=True, blank=True)
    yellow_cards = models.PositiveIntegerField(null=True, blank=True)
    shots_on_target = models.PositiveIntegerField(null=True, blank=True)
    is_final = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["match", "side"],
                name="unique_match_statistics_side",
            ),
            models.CheckConstraint(
                condition=models.Q(side__in=["home", "away"]),
                name="match_statistics_valid_side",
            ),
        ]

    def __str__(self):
        return f"{self.match} - {self.side} statistics"

    @property
    def team(self):
        if self.side == self.Side.HOME:
            return self.match.home_team
        if self.side == self.Side.AWAY:
            return self.match.away_team
        message = "Statistics side must be home or away."
        raise ValueError(message)


class FixtureImportRun(models.Model):
    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        PARTIAL = "partial", "Partial"
        FAILED = "failed", "Failed"

    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    date_from = models.DateField()
    date_to = models.DateField()
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.RUNNING,
    )
    results = models.JSONField(default=list, blank=True)

    def __str__(self):
        return f"Fixture import run {self.pk}"


class KickoffAlert(models.Model):
    match = models.OneToOneField(
        Match,
        on_delete=models.CASCADE,
        related_name="kickoff_alert",
    )
    kickoff = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return str(self.match)


class MatchAnalysisSnapshot(models.Model):
    class Kind(models.TextChoices):
        PREDICTION = "prediction", "Pre-match prediction (v1)"
        PREDICTION_V2 = "prediction_v2", "Pre-match prediction (v2)"
        OBSERVATION = "observation", "Match observation"

    match = models.ForeignKey(
        Match, on_delete=models.CASCADE, related_name="analysis_snapshots"
    )
    kind = models.CharField(max_length=13, choices=Kind.choices)
    baseline_evidence = models.JSONField(default=dict, blank=True)
    captured_at = models.DateTimeField(auto_now_add=True)
    match_status = models.CharField(max_length=12, choices=Match.Status.choices)
    home_expected_corners = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    away_expected_corners = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    home_corners = models.PositiveIntegerField(null=True, blank=True)
    away_corners = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ("-captured_at", "-pk")
        constraints = [
            models.UniqueConstraint(
                fields=["match"],
                condition=models.Q(kind="prediction"),
                name="unique_match_analysis_prediction",
            ),
            models.UniqueConstraint(
                fields=["match"],
                condition=models.Q(kind="prediction_v2"),
                name="unique_match_analysis_prediction_v2",
            ),
        ]

    def __str__(self):
        return f"{self.match} - {self.get_kind_display()}"


class LiveMatchSample(models.Model):
    match = models.ForeignKey(
        Match, on_delete=models.CASCADE, related_name="live_samples"
    )
    captured_at = models.DateTimeField(auto_now_add=True)
    elapsed_minute = models.PositiveSmallIntegerField(null=True, blank=True)
    rivalry_label = models.CharField(max_length=120, blank=True)
    fixture = models.JSONField()
    team_statistics = models.JSONField(default=list, blank=True)
    player_statistics = models.JSONField(default=list, blank=True)
    forecasts = models.JSONField(default=dict, blank=True)
    shadow_forecasts = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ("-captured_at", "-pk")
        indexes = [
            models.Index(
                fields=["match", "-captured_at"], name="live_sample_match_time"
            )
        ]

    def __str__(self):
        return f"{self.match} - {self.captured_at}"


class CornerAlert(models.Model):
    match = models.ForeignKey(
        Match, on_delete=models.CASCADE, related_name="corner_alerts"
    )
    sample = models.ForeignKey(
        LiveMatchSample, on_delete=models.CASCADE, related_name="corner_alerts"
    )
    side = models.CharField(max_length=4, choices=MatchTeamStatistics.Side.choices)
    threshold = models.PositiveSmallIntegerField()
    probability = models.FloatField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-pk")
        constraints = [
            models.UniqueConstraint(
                fields=["match", "side", "threshold"], name="unique_match_corner_alert"
            ),
        ]

    def __str__(self):
        return f"{self.match} - {self.side} {self.threshold}+ corners"
