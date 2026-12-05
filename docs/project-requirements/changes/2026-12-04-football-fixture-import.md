# Manual API-Football fixture and result import

- Date 2026-12-04
- Type feature
- Branch `feature/football-fixture-import`
- Status complete

## Requirement and scope

Import fixtures and results for one enabled competition, one cataloged season,
and an explicit inclusive date range. Daily scheduling and match statistics
ingestion are outside this slice.

## Acceptance criteria

- Select an enabled league by API-Football ID and require season and dates.
- Upsert existing fixtures by provider ID, preserving zero scores and nulls.
- Resolve season membership and refresh teams once when needed.
- Report unresolved fixture IDs and preserve successful fixture writes.
- Make imported fixtures and scores inspectable in Django admin.

## Implementation

Apply migration `matches.0002_fixture_results`, then run:

```sh
just manage sync_football_fixtures 140 --season 2026 --from 2026-12-01 --to 2026-12-08
```

The command checks that the league and its country are enabled and that the
season exists in the catalog. It requests the inclusive UTC window through
the shared API-Football client. An empty provider window is valid, including an
HTTP 204 response. The client rejects paginated responses; use shorter windows
if the provider returns more than one page.

Each fixture must belong to the requested league and season. The import
checks the season's team memberships and refreshes them at most once when
needed. Valid fixtures are saved by provider ID in one transaction.
Unresolved or unsupported fixtures appear on stderr and cause a nonzero exit
after saving the valid rows.

The migration adds nullable goals and shootout totals. Goals come from the
provider's final goals for finished or awarded matches. Shootout totals are
stored separately. Scheduled, live, and other unfinished matches keep null
scores. Suspended and awarded matches have explicit statuses so analyses can
distinguish them from normally completed matches. Django admin shows imported
fixtures and their scores under existing permissions.

To roll back the command, stop using it. Keep the migration applied to
preserve scores and new statuses. A schema downgrade would drop score fields
and require remapping any suspended or awarded matches first.

## Verification

- All 64 tests passed with migrations enabled on isolated PostgreSQL.
- The command test verified a missing team refresh, an unresolved fixture,
  and a rerun updating kickoff and a 0–0 result with separate shootout totals.
- Django admin was verified against the imported match from the same test
  database, including provider ID, score, and team relationships.
- Ruff, migration drift, and diff checks passed.

## Handoff

Run the La Liga pilot with the configured API key. Live API-Football data and
the user's local database are outside the mocked verification run.

### Daily fixture retrieval

- Status complete
- Run every day at 23:00 in America/Mexico_City through Celery Beat.
- Refresh a rolling window for current seasons of enabled competitions.
- Store per-season fixture counts and issues for staff review.

The daily job reuses the fixture importer for provider-marked current seasons
of enabled competitions. It anchors the window to the Mexico City calendar
date and queries UTC dates from three days back through seven days ahead,
inclusive. Each season is written independently. Provider errors are recorded
and the job continues through the remaining seasons. Transient failures of a
fixture request trigger one retry after five minutes. A PostgreSQL advisory
lock prevents overlapping batch runs.

Apply migration `matches.0003_fixtureimportrun`. Run
`just manage refresh_football_fixtures --install-schedule` to install or
update **Daily football fixture refresh**. The batch can be run manually with
`just manage refresh_football_fixtures`. Staff can inspect run windows,
fixture counts, and issues under **Fixture import runs**. Disable the Beat
entry to stop automatic dispatch while retaining run history.

All 66 tests passed with migrations enabled in isolated PostgreSQL, including
current-season filtering, partial failure reporting, admin verification from
the same database, and idempotent schedule installation. Ruff, migration drift,
and diff checks passed.

Local rollout applied migration 0003 and verified that the enabled Beat entry
targets `bet_app.apps.matches.tasks.refresh_daily_fixtures` with crontab
`0 23 * * *` in `America/Mexico_City`. The worker and Beat containers were
running. The first scheduled provider run has not been observed.

### Admin kickoff alert pilot

- Status complete
- Create a visible admin alert for a scheduled match within 30 minutes of
  kickoff and keep a single record per fixture.
- Poll the locally imported fixtures every five minutes for one enabled
  league. The initial pilot uses La Liga.

Apply `matches.0004_kickoffalert`, then install the La Liga pilot with
`just manage monitor_football_kickoffs 140 --install-schedule`. Run the same
command without the option to check for eligible fixtures immediately.
The monitor uses the locally imported kickoff and status. Each alert stores
the kickoff at alert time and links to the fixture, whose current status is
shown alongside it in **Kickoff alerts**. The database enforces one alert per
match, including when a kickoff is changed after an alert was created.
Disable **Football kickoff alert pilot** in Periodic tasks to stop the
monitor while retaining existing alert history. No outbound channel is used.

All 68 tests passed in isolated PostgreSQL with migrations enabled. The
admin test verified the fixture and kickoff snapshot against the same
database and checked the displayed Mexico City time. Local Docker applied
migration 0004 and verified the enabled five-minute Beat task for league
140. No live kickoff alert has been observed yet.

### Expand kickoff alerts to all enabled competitions

Use `just manage monitor_football_kickoffs --all-active --install-schedule`
to update the existing five-minute task in place. The monitor looks up the
enabled competition and country scope on each run. Staff can opt leagues in
or out using the existing catalog flags. Single-league runs remain available.
The existing per-match uniqueness and admin-only delivery are preserved.

All 69 tests passed in isolated PostgreSQL with migrations enabled.
Tests verified that enabling a league takes effect on the next run, and that
the all-leagues installer updates the existing Beat entry. Verified the
enabled schedule in local Docker with La Liga, Ligue 1, and Premier League
in scope. The verification did not wait for a live alert.
