# API-Football team import

- Date 2026-12-03
- Type feature
- Branch `feature/football-team-import`
- Status complete

## Requirement and scope

Run a manual team, home venue, and participation import for one enabled competition and season.

## Acceptance criteria

- Accept an API-Football league ID and an optional season year.
- Default to the competition's current season when it is unambiguous.
- Store teams and venues by provider ID and participation by team and season.
- Keep records unique across reruns and report empty imports and missing venues.

## Implementation

Run `just manage sync_football_teams 262` for the current season of league 262,
or add `--season 2025` for that season. The command requires
`API_FOOTBALL_KEY` and honors country and competition opt-ins. It requests
`/teams` with the league ID and season year through the shared catalog client.

The command writes teams, venues, and participation in one database transaction.
It links team countries by the provider's country name when present in the
catalog. Missing venue data preserves existing venue links. Existing
participation activation flags are preserved; new rows use the model default.
An empty response fails before any writes. There are no schema changes.

## Verification

- Ruff lint and format checks passed for `bet_app/apps/core_data`.
- All 59 tests passed with SQLite and `--no-migrations`. The existing site
  migration requires a PostgreSQL sequence, so migrations were skipped for
  that run.
- The team import test mocked API-Football and verified default and explicit
  seasons, rerun behavior, and preservation of participation and venue links.

## Handoff

Run the command for the first selected league using the configured provider key.
A live API import has not been run.

### Just command follow-up (2026-12-04)

Just reproduced the missing-recipe error when invoked as `just manage.py`.
The development reference now gives the exact `just manage` invocation.
The recipe forwards arguments individually, preserving spaces and quotes.
A stub Docker executable verified the local Compose file, team import arguments,
and a quoted Django shell argument. No container or import ran for this check.

### Batch import follow-up

The user verified a live single-league import for La Liga. Run
`just manage sync_football_teams --missing` to import the current season of
each enabled competition whose season has zero participation rows. Use
`--season YEAR` to select a specific year across enabled competitions.
Any participation row counts, including inactive rows. Use the existing
single-league invocation to refresh a partially populated season.

The batch uses the same per-season transaction as the single-league command.
It reports imported, skipped, and failed seasons. Season selection and
provider errors are reported per league, and the command returns a nonzero
exit status after processing the batch if any league failed.

Ruff and all 60 tests passed with SQLite and `--no-migrations`. The batch
test verified skipping imported and inactive competitions, continuing after
an empty provider response, and retrying only the remaining season. The
batch test used mocked provider responses.

### Team admin follow-up

Django admin exposes imported teams by name, code, and API-Football ID,
with country and team-type filters. Team details show the home venue and
read-only season memberships. Teams enter the catalog through the import
command, and the provider ID is read-only in the team form. Venues have a
searchable admin list and detail view. Existing Django permissions apply.

The import test compares the team list search result, team detail, season
membership, and venue detail with records from the same test database.
Ruff and all 60 tests passed on SQLite with migrations disabled.

### Weekly catalog workflow v1

- Status implemented and verified in test environment
- Run a shared catalog refresh manually or via Celery Beat on Mondays at
  21:00 in America/Mexico_City.
- Keep run timestamps and per-country/per-season results visible in Django admin.
- Refresh current and nearest upcoming seasons and keep manual opt-ins.
- Prepare season and team data for downstream analysis, with analysis kept on
  its own execution path.

The weekly workflow shares the catalog and team persistence functions with the
existing commands. It refreshes competitions for opted-in countries, then
refreshes provider-marked current seasons and the nearest upcoming season for
enabled competitions. It preserves opt-ins and existing season memberships.
A season with an upcoming start and an empty team list is recorded as pending.
A provider failure records its scope, timestamp, and error. Recoverable
transport failures and HTTP 429 or 5xx responses trigger one Celery retry
after five minutes. The retry starts a new run. A PostgreSQL advisory lock
prevents concurrent manual and scheduled workflow runs.

Deploy the code with the worker and Beat, and make `API_FOOTBALL_KEY` available
to the worker. Apply migration 0006 with `just manage migrate`, then run
`just manage refresh_football_catalog` and inspect **Football catalog runs**
in Django admin. Enable the schedule with
`just manage refresh_football_catalog --install-schedule`. This creates or
updates one enabled Beat task. Disable **Weekly football catalog refresh**
under **Periodic tasks** to stop dispatching without affecting run history.

Rollover populates the same competition-season, team, and participation records
that fixture ingestion will use. The analysis handoff should stay explicit:
run fixture ingestion and verify fixture and result coverage for the target
season before starting season-dependent analysis. Team availability alone
does not establish fixture or statistics coverage.

Verification passed against isolated PostgreSQL with migrations enabled
and mocked provider responses. All 62 tests passed, including the schedule
installation, rollover, run history, and Django admin checks. Ruff and the
migration drift check passed. Live provider and worker dispatch verification
remain rollout checks. The schedule was installed only in the test database.
