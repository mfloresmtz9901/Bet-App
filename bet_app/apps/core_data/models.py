from django.db import models


class Country(models.Model):
    code = models.CharField(max_length=6, unique=True)
    name = models.CharField(max_length=100, unique=True)
    flag = models.URLField(max_length=200, blank=True)
    deactivate = models.BooleanField(default=True)

    def __str__(self):
        return self.name


UEFA_CLUB_CUP_IDS = (2, 3, 848)
INTERNATIONAL_CLUB_CUP_IDS = (*UEFA_CLUB_CUP_IDS, 17)


class CompetitionQuerySet(models.QuerySet):
    def enabled_for_import(self):
        return self.filter(active=True, deactivate=False).filter(
            models.Q(country__deactivate=False)
            | models.Q(
                country__isnull=True,
                remote_id__in=INTERNATIONAL_CLUB_CUP_IDS,
                type="Cup",
            ),
        )


class Competition(models.Model):
    class Format(models.TextChoices):
        LEAGUE = "League", "League"
        CUP = "Cup", "Cup"
        MIXED = "Mixed", "Mixed"

    remote_id = models.IntegerField(unique=True)
    country = models.ForeignKey(
        Country,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="competitions",
    )
    name = models.CharField(max_length=100)
    type = models.CharField(
        max_length=50,
        choices=Format.choices,
        blank=True,
    )
    logo = models.URLField(max_length=200, blank=True)
    active = models.BooleanField(default=False)
    deactivate = models.BooleanField(default=False)

    objects = CompetitionQuerySet.as_manager()

    def __str__(self):
        return self.name


class CompetitionSeason(models.Model):
    competition = models.ForeignKey(
        Competition,
        on_delete=models.CASCADE,
        related_name="seasons",
    )
    year = models.IntegerField()
    current = models.BooleanField(default=False)
    fixture_statistics_available = models.BooleanField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["competition", "year"],
                name="unique_competition_season",
            ),
        ]

    def __str__(self):
        return f"{self.competition.name} - {self.year}"


class Venue(models.Model):
    remote_id = models.IntegerField(unique=True)
    name = models.CharField(max_length=150)
    city = models.CharField(max_length=100, blank=True)
    capacity = models.IntegerField(null=True, blank=True)
    surface = models.CharField(max_length=50, blank=True)
    altitude = models.IntegerField(null=True, blank=True)

    def __str__(self):
        return f"{self.name} - {self.city}"


class Team(models.Model):
    class TeamType(models.TextChoices):
        UNKNOWN = "unknown", "Unknown"
        CLUB = "club", "Club"
        NATIONAL = "national", "National"

    remote_id = models.IntegerField(unique=True)
    code = models.CharField(max_length=3, blank=True, default="")
    name = models.CharField(max_length=100)
    team_type = models.CharField(
        max_length=10,
        choices=TeamType.choices,
        default=TeamType.UNKNOWN,
    )
    logo = models.URLField(max_length=200, blank=True)
    country = models.ForeignKey(
        Country,
        on_delete=models.SET_NULL,
        null=True,
        related_name="teams",
    )
    founded = models.IntegerField(null=True, blank=True)
    venue = models.ForeignKey(
        Venue,
        on_delete=models.SET_NULL,
        null=True,
        related_name="home_teams",
    )

    def __str__(self):
        return self.name


class Participation(models.Model):
    season = models.ForeignKey(
        CompetitionSeason,
        on_delete=models.CASCADE,
        related_name="participations",
    )
    team = models.ForeignKey(
        Team,
        on_delete=models.CASCADE,
        related_name="participations",
    )
    active = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["season", "team"],
                name="unique_team_season_participation",
            ),
        ]

    def __str__(self):
        return f"{self.team.name} - {self.season}"


class FootballCatalogRun(models.Model):
    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        PARTIAL = "partial", "Partial"
        FAILED = "failed", "Failed"

    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.RUNNING
    )
    results = models.JSONField(default=list, blank=True)

    def __str__(self):
        return f"Football catalog run {self.pk}"
