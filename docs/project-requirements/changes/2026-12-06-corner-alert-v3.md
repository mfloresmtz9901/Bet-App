# Live corner market forecasts v3

- Date 2026-12-06
- Type feature
- Branch `feature/telegram-bot-creation`
- Status experimental Telegram cutover active locally

## Requirement and scope

Continue the corner-alert pilot with a shadow forecast that scores the live
line offered for the home team, away team, or match total. At 26:14 in the
Newcastle example, five home corners and a quoted team line of over 9.5
required five more home corners. The candidate must score that exact target.

The [Gemini proposal](https://share.gemini.google/JH3CbyVouBWi) informs the
combined remaining-corner estimate, offset comparison, and provisional
selection criteria. Use the existing v1 pace inputs for the first comparison.
Treat current +1.5 and +2.5 as research lines. A priced shadow candidate
requires a fresh, active full-time quote for the exact scope and line.

## Acceptance criteria

- [x] Capture API-Football full-time half-point corner lines by market and
  record availability, timestamp, price, and modeled probability.
- [x] Score both team scopes and the combined scope. Require both pace
  estimates to score a match total. Exclude different periods and settlement
  rules from candidate selection.
- [x] Select at most one shadow candidate per sample. Expose quote evidence,
  forecasts, and candidate in Django admin for later replay.
- [x] Apply the migration and verify the standard worker path, provider
  failure handling, and the existing corner and Telegram checks.

## Implementation

The [live monitor](../../../bet_app/apps/matches/live_match_monitor.py) fetches
one odds payload per eligible fixture per poll when
`CORNER_MARKET_SHADOW_ENABLED=True`. The odds request has a five-second
timeout. The setting defaults to false. Migration `0010` adds a separate
snapshot table linked to live samples. With the flag off, the worker keeps its
existing polling and alert behavior. Turning off the flag preserves snapshots.

The [market forecast](../../../bet_app/apps/matches/corner_markets.py) combines
the two teams' expected remaining counts for the match total, using an
independent Poisson approximation. It calculates the number of additional
corners required by each offered half-point line. Quotes qualify for the
shadow comparison if they are active, at most 90 seconds old, and within one
match minute of the data sample. The trial candidate gates are 62% model
probability, price of at least 1.65, and a six percentage-point difference
above the quote's break-even probability. Rank qualifying quotes by modeled
expected return. Current +1.5 through minute 81 and current +2.5 through
minute 72 are stored as research forecasts. During the initial shadow pass,
Telegram delivery used v1. v2 remains available for comparison.

Staff can search for a fixture by provider ID in **Live corner market
snapshots**. The detail view shows the linked sample, quote status, provider
timestamp, quoted prices, modeled probabilities, and the shadow candidate.

## Verification

API-Football returned live `Total Corners` market 37 for Newcastle vs.
Sunderland and Everton vs. Fulham. The market catalog identifies home and
away totals as 169 and 176 and first-half totals as distinct markets. Those
team markets were absent from the two sampled fixture responses.

The full test suite passed with migrations enabled (87 tests). Ruff lint
and formatting, migration drift, and `git diff --check` passed. The focused
tests cover the 9.5 Newcastle-style team line, scope and period isolation,
combined calculations, and stale, suspended, missing, and failed quotes.

Applied migration `0010` to local Docker. A standard worker-path run with
the shadow setting enabled saved 11 market snapshots from 14 live samples.
Ten had current full-match quotes and one had a mismatched provider minute.
Six quotes could be scored. No candidate cleared the trial gates and no
team market appeared in that pass. A direct database read and an authenticated
admin request showed the same Everton vs. Fulham snapshot (ID 1), its linked
fixture, available status, and over 12.5 at 1.833.

Repeat the verified local check with
`docker compose -f docker-compose.local.yml exec -T -e CORNER_MARKET_SHADOW_ENABLED=True django /entrypoint python manage.py shell -c 'from bet_app.apps.matches.tasks import monitor_corner_alerts; print(monitor_corner_alerts.run())'`.
The initial shadow pass used a command override while the existing worker
stayed online for the Telegram pilot.

## Handoff

Compare live v3 offers and alerts against final outcomes by market scope
before setting production thresholds. The [v4 evaluation workflow](2026-12-06-corner-alert-v4-evaluation.md)
captures the proposed calibration, market availability, and replay checks.

## Experimental Telegram cutover

The local Sunday pilot will send new v3 alerts through the configured private
Telegram chat until Mexico City midnight. Keep historical alerts and delivery
attempts and continue collecting v1 forecasts for comparison. Each v3 alert
identifies an exact full-time quote and is unique per fixture, scope, and line.
Check quote freshness again before dispatch. Verify the live worker and send
one clearly labeled v3 demo for immediate review.

Migration `0011` preserves existing alerts and deliveries as v1 and includes
the version in the alert uniqueness constraint. The live worker continues
writing v1 alerts for evaluation. The Telegram task selects the configured
version and uses the existing per-alert and chat delivery records. A later
poll that changes the market candidate will suppress an older quote with a
different line, scope, or price. Alerts retain the existing no-retry behavior
after a rejected or uncertain send.

Installed v3 at 08:54 Mexico City time, with automatic expiration at midnight.
The regular and priority polls collect v3 quotes during this window. Telegram
confirmed the labeled v3 demo (message 18). All 89 tests passed, covering
scope and freshness, a superseded market, isolation from v1 delivery, and the
switch back to v1. Ruff and migration consistency checks passed.

The immediate real-provider run processed 11 samples and captured five
market snapshots, two with available quotes. No live v3 alert qualified.
Both the direct delivery check and the scheduled worker completed with no
sends, rejections, or uncertain outcomes. For the weekend review, compare
Telegram deliveries by alert version and report the demo separately from
qualifying fixture alerts.

Use the Telegram-configured worker to switch the pilot back to v1 while
preserving its midnight boundary.

```bash
docker compose -f docker-compose.local.yml exec -T celeryworker /entrypoint python manage.py telegram_corner_alerts --install-schedule --today-only --alert-version v1
```

## Faster Telegram dispatch

The pilot generated eight v3 alerts before this change. Seven of their
quotes were already 90.3–124.1 seconds old at the first scheduled check,
while the delivered quote was 88.5 seconds old. All eight quotes were
within the 90-second freshness limit when their alerts were created.

Queue targeted delivery after each new v3 alert commits. Keep the existing
one-minute sweep as fallback and share the same quote eligibility and
delivery deduplication checks. Honor the active pilot version, start and
expiry times, and alert cutoff. Previously expired alerts stay expired.

The worker queues the individual alert with a deadline of 90 seconds after
the provider quote timestamp. The delivery task checks the current pilot
settings before selecting the alert. No schema or Beat schedule update is
required. Disabling the v3 pilot also stops the targeted deliveries.

All 95 tests passed with migrations. The regression test used a quote that
was 73 seconds old at alert creation. The minute sweep skipped it, while
the immediate path delivered it once in the test and the fallback did not
duplicate it. Ruff and `git diff --check` passed. The running Docker worker
executed the new task via Redis for an expired alert and made zero delivery
attempts. The scheduled fallback remains enabled through midnight.
