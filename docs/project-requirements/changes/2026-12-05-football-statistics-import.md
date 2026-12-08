# Manual API-Football statistics import

- Date 2026-12-05
- Type feature
- Branch `feature/football-statistics-import`
- Status complete

Import one stored fixture's current per-team statistics by API-Football fixture
ID. Match provider team IDs to home and away, preserve zero and null as
distinct values, and update one row per match side. Show current counts in
Django admin. Report empty and partial responses. Live scheduling and
historical snapshots are outside this slice.

Run `just manage sync_football_statistics FIXTURE_ID` with the match's
`remote_id` and the configured `API_FOOTBALL_KEY`. The shared client requests
`/fixtures/statistics` and maps Corner Kicks, Yellow Cards, and Shots on Goal
to the existing match statistics fields. An empty response leaves stored
statistics intact. A missing team block leaves that side intact and is
reported. Within a returned team block, a missing metric is recorded as null.
Unknown or duplicate teams fail before writes. Statistics appear on the
match detail page in Django admin.

All 70 tests passed on isolated PostgreSQL with migrations enabled. The
statistics test exercised the command and shared HTTP client against a
stubbed response and compared the admin inline to the same database rows.
Ruff and diff checks passed. No live provider call was made.

### Historical backfill and matchday sampling

- Status complete
- Import fixtures and collect final corner statistics for the previous 30
  completed Mexico City calendar dates across enabled competitions.
- Provide a manual matchday pass that refreshes today's fixture statuses
  before collecting teams' latest live and final statistics.

Run `just manage migrate matches` for the final-statistics flag. Then run
`just manage collect_football_statistics` for the last 15 completed dates, or
`just manage collect_football_statistics --today` to refresh and sample
today's matches on demand. Both use the Mexico City calendar. The backfill
checks season-start years that could cover the window. The matchday pass
refreshes current-season fixture statuses and prioritizes live matches.
Confirmed no-coverage seasons still receive fixture updates.

Use `--limit N` to bound statistics requests in a pass. Fixture discovery
requests are separate. Finished fixtures with two recorded final corner
totals are skipped. A live sample stays provisional and receives a fresh
request after the fixture finishes. Existing totals start with unknown
finality and can be collected again. Empty or partial statistics can be
retried on later passes. Disabling use of this command stops the workflow.
Keep the additive migration applied to retain finality metadata.

All 71 tests passed on isolated PostgreSQL with migrations enabled. The
collection test checked the request budget, live priority, final refresh of
previously sampled live fixtures, and the historical window. Local migration
0005 applied successfully. The December 5 matchday run refreshed 16 fixtures
across three enabled leagues and requested three statistics responses. Two
fixtures had corner counts for both teams. The full historical run was not
executed.

### 15-day match retrieval

- Status complete
- Use the existing fixture and statistics collection workflow for the previous
  15 completed Mexico City calendar dates.
- Verify that both endpoints of the date window are included, older fixtures
  are excluded, and matchday sampling still works. Keep the default run
  uncapped and retain the existing final-statistics skip.

The default historical window now covers yesterday and the preceding 14
dates. Run `just manage collect_football_statistics` to retrieve it.
Deploying the command change enables the new window. Revert the window
constant to 30 to restore the earlier default.

All 71 tests passed on isolated PostgreSQL. The collection test verified the
provider date parameters, both Mexico City window boundaries, and matchday
sampling. Ruff formatting, lint, and `git diff --check` passed. No live
provider requests were made for this iteration.

The live run on December 5 synced 72 finished fixtures for November 20
through December 4, Mexico City time. La Liga synced 23, Ligue 1 synced 19,
and Premier League synced 30. The local database had 144 final team
statistics rows with corner totals across these fixtures. The command
issued zero additional statistics requests and reported no failures.

### Matchday analysis

- Status complete
- Add a manual workflow for today's Mexico City fixtures. Refresh through the
  existing matchday collector, freeze a pre-kickoff corner baseline using the
  previous 15 completed dates, and keep timestamped live and final comparisons.
- Verify that later passes preserve the pre-kickoff estimate and that no
  prediction is created after kickoff. Expose saved analyses to Django staff.

Apply migration 0006 with `just manage migrate matches`. Run
`just manage analyze_football_matchday` before kickoff and repeat during
play and after full time on the same Mexico City date. Each invocation
uses the existing matchday fixture and statistics collector. The command
is manual. Stopping its invocation stops new snapshots and preserves
the existing analysis records.

For each scheduled fixture, the command averages the finalized corner
counts recorded for each team across the previous 15 completed dates.
For example, recorded totals of 4 and 7 give an estimate of 5.50. An
unavailable side stays null, and a reported zero is included in the mean.
The first saved pre-kickoff estimate is retained on future passes. Live
and final observations store cumulative corners beside the original
estimate. Observations can be stored for fixtures first seen in play,
with null estimates. Live counts must come from the current collection
pass. Consecutive observations with identical status and values are skipped.

`MatchAnalysisSnapshot` stores the analysis separately from the latest
provider statistics. Authorized staff can inspect it in Django admin.
The full suite passed on isolated PostgreSQL (72 tests). The workflow
test ran the management command with stubbed provider collectors and
verified the kickoff gate, estimate persistence, live and final counts,
and repeat-run behavior. It queried the saved final snapshot through
the ORM and compared its match ID, away estimate, and final corner count
with the same record in Django admin. Ruff and diff checks passed.
The new migration and command were exercised against the test database.

Applied migration 0006 to the local Docker database on December 5 after
`just down`. The live analysis synced 16 fixtures and received corner
counts for both teams in all six statistics responses. It saved nine
predictions and six observations. `just up` restored the stack. Docker
Compose reported all six services running.

### Live corner alert pilot

- Status complete
- Persist timestamped fixture, team and player data for enabled live matches
  and use the saved pre-match baseline to estimate each team's probability
  of reaching five corners.
- Create one internal alert per match side when the estimate meets the pilot
  threshold and the team missed the same line in at least one of its last
  two eligible fixtures. Keep the recent-results rule separate from the
  probability. Keep all forecasts that could be calculated for replay.
- Verify the provider collection, recent-results gate, repeated polls, and
  Django admin records. Provide a manual poll and opt-in Celery Beat schedule.

Apply migration 0007 with `just manage migrate matches` and use
`just manage analyze_football_matchday` before kickoff to sync fixtures and
save their baselines. Poll live fixtures with
`just manage monitor_football_corners`. The opt-in
`--install-schedule` flag installs the every-minute Celery Beat job
`Football live corner alert pilot`. Disable that periodic task to stop
scheduled collection while retaining its samples and alerts.

The poll reads live fixtures for enabled competitions and matches them to
local fixtures. Each sample saves the live fixture state, events and lineups
when available, raw team and player totals, and a copy of the staff-editable
rivalry label. The fixture response provides period, elapsed minute, score,
and competition round. Optional feed errors are reported separately, so a
player feed failure can still leave a usable team sample. A missing corner
count suppresses the forecast for that side. Alerts stay in Django admin.

The first forecast models team corners in regulation. From minute 15 until
minute 90, it blends the frozen pre-match rate with a recent 10–20 minute
corner rate when available and the cumulative rate otherwise. The prior has
the weight of 60 minutes. For example, a pre-match baseline of six, with
four corners at 60 minutes and no recent sample, gives an expected two more
corners in the remaining 30 minutes. The Poisson chance of at least one
more is about 86%. A pilot alert requires an estimate of at least 65% for
five corners, a target still in play, and at least one miss across the two
latest recorded finished fixtures in the 15-day lookback. The results
filter leaves the probability unchanged. The threshold and weights are
provisional. Player and rivalry inputs are captured for replay and have no
weight in this version. Existing historical team totals are cumulative,
including extra time when present.

All 75 tests passed on isolated PostgreSQL. The command test used stubbed
provider responses to verify capture, a player-feed error, the recent pace
window, and deduplication. It compared the database sample and alert IDs,
team data, and saved probability with the corresponding Django admin
records. Schedule installation was tested twice. Ruff and diff checks
passed. No local migration, live API poll, or schedule activation was
performed for this iteration.

### Adaptive alert polling

- Status complete
- Run kickoff and live corner discovery checks every three minutes.
- Between full rounds, retrieve only fixtures whose latest fresh forecast
  meets the existing 65% corner alert rule.

Each three-minute round discovers live fixtures for enabled leagues and
prepares missing pre-kickoff baselines from locally imported fixtures and
finalized corner statistics. The two intervening minute slots query only
fixtures with a qualifying forecast on their latest sample from the previous
three minutes. The expedited round makes no provider request without eligible
fixtures. It batches up to 20 fixture IDs per request and uses embedded
statistics where available. A later sample that no longer qualifies returns
the fixture to ordinary polling. Corner-alert rules and deduplication are
unchanged. An advisory lock prevents overlapping scheduled corner rounds.

Apply pending matches migrations, then run
`just manage monitor_football_kickoffs --all-active --install-schedule` and
`just manage monitor_football_corners --install-schedule`. The former updates
the existing kickoff task. The latter updates the regular corner task and
installs its expedited companion. Disable the expedited Beat entry to return
corner collection to the three-minute cadence.

All 76 tests passed in isolated PostgreSQL. The priority test verified
that a newer low forecast supersedes an older qualifying one, only the
qualifying fixture ID is requested, and a completed fixture leaves priority
polling. Local Docker reported no pending migrations and verified all three
enabled schedule rows. A live qualifying fixture was not observed.

### Regulation-only corner forecast comparison

- Status complete
- Preserve API-Football fixture status codes and freeze a separate v2
  pre-match baseline from confirmed regulation league results.
- Save v2 alongside v1 on each eligible live sample. Keep alert generation
  and polling decisions on v1 during the comparison.

Migration 0008 preserves the latest API-Football status code on each fixture.
Existing fixtures keep an unknown code until refreshed. V2 freezes a separate
pre-kickoff estimate from up to eight completed league fixtures with
provider status FT and final corner totals. Three qualifying matches enable
the match-count baseline. If fewer are available, two within the prior 15
days can bootstrap an estimate. Each v2 baseline records sample sizes and
source fixture IDs. Extra-time, shootout, and unverified results do not
qualify. The same live pace calculation runs with both baselines so the
comparison isolates the baseline change.

Staff can compare v1 and v2 in **Live match samples** and inspect the v2
inputs under **Match analysis snapshots**. The probability gate, alert
records, and adaptive polling continue to use v1. Venue splits, scoreline
and red-card multipliers, and changes to the recent-results gate are deferred
until a replay can assess their effect.

All 77 tests passed with migrations enabled in isolated PostgreSQL, and
Ruff, migration drift, and diff checks passed. The regression test verified
that known extra-time, penalties and unknown completion codes do not enter
v2, the v1 and v2 estimates coexist, and alerts still use v1.

Local rollout applied migration 0008. The European scope was the top
domestic league in each European country the user had already enabled.
Bundesliga, Serie A, Jupiler Pro League, Primeira Liga, and Eredivisie
were activated alongside La Liga, Ligue 1, and Premier League. The team
import added 92 team-season links, and fixture run 5 synced 109 fixtures
across all eight leagues for December 2–12. No country flags were changed.

The bounded historical collection refreshed 159 fixtures for November
20 through December 4. All 16 sampled results returned both teams'
corner totals. The local pre-kickoff pass saved six v2 baselines.
A provider-driven live v2 comparison was not observed during rollout.

### UEFA club cup forecast targets

- Status complete
- Discover the Champions League, Europa League, and Conference League by
  provider ID. Treat these World cups as eligible when active without a
  national association, including during weekly catalog refresh.
- Forecast UEFA fixtures with the existing v2 domestic regulation baseline.
  Keep cup results outside that baseline and keep v1 in charge of alerts.

Use `just manage sync_football_catalog uefa` to discover the three cups by
provider ID. API-Football groups them under World. The catalog leaves their
country unset and honors the existing competition Active and Deactivate
flags. Only these known cross-border cups bypass the domestic country
filter. The weekly refresh retrieves enabled UEFA cups by ID, sharing the
season and team refresh logic with the domestic catalog. No migration was
required.

All 79 tests passed on isolated PostgreSQL with migrations enabled. The
catalog test verified discovery, explicit activation, and weekly refresh.
The forecast test verified a UEFA target with finalized domestic history and
confirmed that a finished cup match was excluded from the v2 baseline.
Ruff, migration drift, and diff checks passed.

Local rollout verified API-Football IDs 2, 3, and 848 and activated all three
cups. Imported 81, 76, and 165 team-season links respectively. Fixture run 6
synced 18 fixtures per cup for December 2–12, 2026. No live UEFA v2 forecast
was observed during rollout.

### Finished match forecast comparison

- Status complete
- Score paired pre-match v1 and v2 estimates and paired live forecasts
  against finalized regulation corner totals.
- Run locally without writing rows or requesting provider data.

Run `just manage compare_corner_forecasts` for the last 30 days, or
override the window with `--days`. Only confirmed regulation finishes
with finalized corner counts can be scored. Pre-match estimates are
compared on the same team sides using mean absolute error. Live skill is
scored with Brier score using the paired sample closest to minute 60
within minutes 55–65, while the five-corner target was still open. The
report also counts hits among selected probabilities at or above 65%;
this is a probability cutoff check, independent of the alert gate.

The focused command test passed on SQLite with migrations disabled.
The read-only report also ran against local PostgreSQL. The default
window contained 174 regulation finishes and zero paired team estimates
or live forecasts. Six v2 predictions were all for scheduled fixtures at
the time of the check. Ruff and diff checks passed.
