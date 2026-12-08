# Dynamic yellow card alerts

- Date 2026-12-06
- Type feature
- Branch `feature/telegram-bot-creation` for the local pilot
- Status local admin and Telegram pilot active

## Requirement and scope

Forecast total yellow cards by the end of regulation. Update the forecast
when card activity increases late in a match. The alert target should reflect
the new pace and the time remaining. A pre-match expectation of five cards
serves as an input and may lead to a live target of three or four.

## Acceptance criteria

- [x] Reuse stored live samples, both teams' card counts, match minute, and a
  league baseline. Require a reported count for both teams.
- [x] Replay a candidate burst rule for matches with zero or one yellow around
  minute 60, followed by at least two new yellows in ten match minutes.
- [x] Evaluate 3+, 4+, and 5+ total cards while each target remains open. Score
  outcomes against both teams' finalized regulation card counts.
- [x] Record the highest still-open target that clears the trial probability
  threshold as an admin alert. Store the current total, minute, recent card
  count, and estimated probability. Generate at most one alert per fixture.
- [x] Run the analysis on existing live samples through a separate scheduled
  task. Verify admin visibility and compare the described rule with a replay
  of stored samples and confirmed final totals.

## Implementation

Start with both teams' cumulative yellow-card counts and a league-level
pre-match baseline. Use changes in the cumulative counts to measure recent card
activity. Recalculate the chance of reaching each candidate target at the
latest match minute. For example, a match at zero cards around minute 60 that
reaches two by minute 72 can be evaluated for 3+, 4+, and 5+. If the match
instead moves from one card to three, the open candidates are 4+ and 5+.

The [forecast](../../../bet_app/apps/matches/yellow_cards.py) analyzes fresh
second-half samples from minute 60 through 85. It uses the earlier valid
observation nearest minute 60 as the quiet sample. A later observation must
show an increase of at least two cards from a valid sample within ten match
minutes, with nondecreasing counts for both teams. Blending the recent pace
with 15 minutes of league-average pace gives an estimated remaining count
through minute 90. The baseline uses five to twenty same-season fixtures
with confirmed regulation finishes and both teams' final counts. Prior
fixtures must have kicked off at least three hours before the target match.

The [independent job](../../../bet_app/apps/matches/management/commands/analyze_football_yellow_cards.py)
runs every minute and uses samples already collected by the match monitor.
It records each eligible forecast and creates one admin alert per fixture
when an open target reaches the trial 65% threshold. The alert stores the
highest qualifying target. Migration `0012` adds the two tables. Disable
**Football live yellow card analysis** in Periodic tasks to stop collection
and retain the stored records. The private Telegram test uses the delivery
schedule described below.

## Verification

In the initial local coverage check, 1,242 of 1,245 live samples had a
reported yellow-card count for both teams. A read-only replay found 15 matches
with zero or one yellow between minutes 55 and 65 and confirmed final totals.
Five showed a burst of at least two additional yellows within ten match
minutes by minute 85. At the first detected burst, 4+ remained open in all
five and hit twice. The 3+ target remained open in one and hit in that match.
The burst replay is exploratory.

Applied migration `0012` locally and enabled the independent Beat task.
Verified a successful worker pass alongside the corner v3 and Telegram
tasks. The initial live check generated zero forecasts and alerts. Both
yellow-card admin lists returned HTTP 200. On the migrated test database,
a burst created one 4+ alert, and the staff detail page matched its database
target and live-sample ID. All 92 tests passed. Ruff lint and formatting,
migration drift, and `git diff --check` passed.

The built-in 30-day replay found zero fixtures with both stored final counts
and live samples in the scoring window. A separate read-only replay used the
provider's confirmed final counts for the six fixtures with historical burst
forecasts. It scored 14 fixture-target pairs with a Brier score of 0.2193.
The trial rule would have issued five alerts and hit three. The case count
is too small to calibrate the 65% threshold. Historical league baselines
use the earlier fixtures' results available at replay time.

Run `just manage analyze_football_yellow_cards --replay-days 30` once final
counts have been imported for the monitored fixtures.

## Handoff

Pair live forecasts and alerts with finalized results over a larger sample.
Review calibration and delivery outcomes before expanding the pilot.

## Private Telegram delivery test

Send new live yellow-card alerts to the existing private Telegram chat on a
separate one-minute schedule through Mexico City midnight. Check that a fresh
sample still shows the target open before dispatching. Keep one delivery
attempt per alert and destination and retain the outcome for admin review.
Send one labeled fictional demo for immediate format review.

Migration `0013` adds **Telegram yellow card deliveries** with a unique
alert-and-chat key. Yellow-card delivery reuses the corner bot's transport
and retains confirmed, rejected, and uncertain outcomes. A send requires a
recently created alert, a fresh signal sample, and a latest sample with both
teams' counts still below the target. The Spanish message includes the signal
minute, match target, recent burst, and estimated probability.

The local test was enabled at 10:10 Mexico City time and expires at midnight.
Telegram confirmed the labeled demo (message 20). The first delivery pass
found no new qualifying fixture alert. Corner v3 delivery was still enabled
under its existing schedule. The 94-test suite passed with migrations,
including duplicate and closed-target suppression, the demo, and independent
scheduling. The authorized test admin saw the same alert ID and successful
delivery as the database query. Ruff and the migration consistency check
passed.

Disable **Telegram yellow card alert delivery** in Periodic tasks to end the
delivery test early. The yellow-card analysis and corner delivery have
independent schedules.

### Shared two-minute fixture polling

The local live monitor now runs every two minutes. The existing priority
rounds occupy odd minutes, so qualifying fixtures can still receive one
update per minute. Each match sample supplies both the corner and
yellow-card workflows. The yellow-card analyzer reads the saved sample
on its existing one-minute schedule without a separate provider request.
The focused schedule test, Ruff, and diff checks passed. Local Beat
confirmed the regular and priority schedules. API-Football reported
4,504 of 300,000 daily requests at the time of the change.

### Dual-regime replay

Evaluate the halftime-anchor and rolling-anchor candidates on stored samples
before using their forecasts for live alert delivery.

Run `just manage analyze_football_yellow_cards --compare-regimes-days 30`
to compare Legacy, V2, V3, and Dual on matched final results. V2 and V3
use the proposed pace formula and global prior fallback. Replay requires
confirmed second-half samples and checks monotonicity within the active
lookback. It applies 70% before minute 60 and 65% thereafter. Dual uses
the higher probability per target when both regimes produce an estimate.
Gate counts are per sample. Brier scores use each variant's first
forecast per fixture and target, so sample sizes differ by variant.

Six focused tests, Ruff, and diff checks passed. After a bounded refresh
of today's results and 18 statistics requests, the local replay scored
nine regulation finishes. Legacy hit 1/1 alerts, and V2, V3, and Dual
each hit 2/3. All variants ran offline against stored samples. Production
trigger decisions still use the legacy rule.

### V3 live selection

The live analyzer now uses only the V3 rolling-window rule. It evaluates
fresh second-half samples from minutes 50 through 82. The quiet observation
and burst come from the preceding 12 match minutes. Live alert thresholds
are 70% before minute 60 and 65% afterward, and the highest qualifying open
target is selected. The existing one-alert-per-fixture rule remains in force.
Telegram verifies that the latest sample is fresh, the target remains open,
and the match has not passed minute 88.

Migration 0014 adds a forecast version. It labels existing records Legacy
and new live forecasts V3. Admin displays the version. The four-variant
replay and the shared feed are unchanged. To roll back live selection,
restore the previous analyzer while retaining the additive version column.
Ruff and 14 focused tests passed, including a live V3 signal before minute
60 and stale and closed-target handling.

Local Docker applied migration 0014. A manual V3 pass completed with
zero forecasts and alerts, and Beat confirmed the one-minute analyzer
is enabled.
