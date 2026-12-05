# API-Football catalog import

- Date 2026-11-28
- Type feature
- Branch `feature/football-catalog-import`
- Status complete

## Requirement and scope

Sync countries, competitions, and seasons from API-Football. Staff select
countries first and then select competitions for downstream imports.

## Acceptance criteria

- New countries and competitions require explicit opt-in.
- Catalog refresh preserves staff selections and updates season coverage.
- Only enabled countries are queried for competitions. Future backfills can
  use a shared competition selection query.

## Implementation

The [catalog command](../../../bet_app/apps/core_data/management/commands/sync_football_catalog.py)
reads `API_FOOTBALL_KEY` from the process environment. It syncs countries by
provider code, competitions by provider league ID, and seasons by competition
and year. Each country's competition refresh runs in a database transaction.
The command reports and skips uncoded entries such as World.

Apply migrations before the first sync. Migration 0005 changes the default for
new countries to deactivated and adds nullable fixture statistics coverage.
Existing country and competition selections keep their stored values. Unknown
coverage stays null. Reversing migration 0005 restores the previous country
default and drops the coverage column.

1. Run `just manage sync_football_catalog countries`.
2. Open Countries in Django admin and clear Deactivate for the desired countries.
3. Run `just manage sync_football_catalog leagues`.
4. Open Competitions and set Active for each selected league. Deactivate
   overrides Active. Future backfills should use
   `Competition.objects.enabled_for_import()` and select seasons explicitly.

## Verification

- Fresh PostgreSQL migration and `makemigrations --check` passed.
- All 58 tests passed. The catalog test verifies opt-in behavior, repeatable
  refresh, season coverage, and both levels of deactivation using mocked
  provider responses. The admin test compares the displayed country against
  its database record and verifies staff access to the competition and season
  lists.
- Ruff lint and formatting checks passed.

## Handoff

Run the catalog command with a configured API key before selecting the first
competition and season. Teams, venues, fixtures, and match statistics are
the next import slice. Verification used mocked provider responses.
