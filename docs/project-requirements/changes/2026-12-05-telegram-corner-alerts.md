# Telegram delivery for corner alerts

- Date 2026-12-05
- Type feature
- Branch `feature/telegram-bot-creation`
- Status implemented, private demo verified

## Requirement and scope

Send newly generated corner alerts to one configured Telegram chat via a
separate Celery task. Keep delivery disabled until explicitly installed.
Store one delivery record per alert and destination, with staff-visible
success, rejection, and uncertain outcomes. Provide a read-only way to
identify the bot and discover a private chat after the user sends /start.

## Implementation and rollout

Store the bot token and numeric private chat ID in the local Django env
file. Run `just manage telegram_corner_alerts --discover-chat` after
sending /start to the bot. The command prints the bot username and
candidate chat IDs without sending messages or selecting a destination.

After migration 0009 and worker recreation with the configured env vars,
`--send-test` sends one explicitly requested test. The separate
`--install-schedule` operation validates the configured destination and
enables one Celery Beat task. It delivers newly created alerts up to five
minutes old and does not replay earlier alerts. Disable **Telegram corner
alert delivery** in Periodic tasks to stop dispatching messages.

Staff can review Telegram corner deliveries in Django admin. Each alert
and chat gets one durable send attempt. An ambiguous transport result
is recorded as uncertain. The worker does not automatically resend
uncertain, rejected, or interrupted attempts. This avoids duplicate
messages after a timeout at the cost of requiring manual review.

The integration uses the existing urllib stack and no webhook.
No token values are included in command output, stored errors, or fixtures.

## Verification

All 82 tests passed on isolated PostgreSQL with migrations enabled.
Mocked sends verified successful and uncertain outcomes, no duplicate
attempt, sanitized error text, and the corresponding Django admin record.
The chat discovery and schedule installer tests used stubbed Telegram
responses. Ruff and migration drift checks passed.

Local Docker applied migration 0009. The Django container reported
`TELEGRAM_BOT_TOKEN` unset. Live bot discovery, a test message, and
automatic delivery activation are pending.

### Private demo verification

The user configured the token and initiated the bot conversation. Chat
discovery verified the bot and found the destination. The user explicitly
approved a single demo send. Telegram confirmed it successfully. The demo
uses the live formatter with fictional data and a DEMO heading. It does not
create a match or alert row. The three focused Telegram tests and Ruff
passed. Automatic delivery remains disabled.

### Spanish formatting and logos

Telegram live alerts and the demo use Latin American Spanish and Telegram HTML
formatting. Names and scores are escaped. Live delivery prefers an API-Football
team logo, then the competition logo. It sends a text message when neither
logo is available or Telegram explicitly rejects the photo request with
HTTP 400. An uncertain photo response does not trigger a second send.

Four focused Telegram tests passed, covering formatted captions, escaped
values, Spanish demo text, and text fallback after photo rejection. No new
live Telegram message was sent during this change.

### Live pilot through Mexico City midnight

Run `just manage telegram_corner_alerts --install-schedule --today-only`
to enable the one-minute delivery job until the next midnight in
America/Mexico_City. The scheduler passes the expiration to the worker.
The configured private chat was verified and the local worker was recreated
to load its credentials. The local pilot ends at 00:00 on December 6,
2026, Mexico City time. The five focused Telegram tests and Ruff passed.

Verified the configured Beat expiration and Celery task registration.
The worker completed live corner checks and its first scheduled delivery
pass with zero sends, zero rejections, and zero uncertain outcomes.
The checked live samples produced no qualifying alert, so the first
real formatted message remains to be observed during the pilot.

### Sunday monitoring and weekend review

On December 6, 2026, enabled the Australian A-League (188) and Japanese J1
League (98) in the local catalog. Imported 14 A-League fixtures and 40 J1
fixtures for the current provider seasons. Sunday had 57 imported fixtures
across the enabled competitions when the schedule was checked. The live
worker collected samples for four of the newly enabled fixtures.

The kickoff and both corner polling jobs are enabled. Private Telegram
delivery resumed at 01:00 Mexico City time and expires at 00:00 on
December 7. Extending the expiry preserved the start of the delivery
window. The worker completed delivery checks and had no qualifying alerts
to send at verification time.

Before Sunday's later kickoffs, a bounded provider backfill supplied both
teams' final corner totals for all 90 historical fixtures requested. Of the
53 Sunday fixtures still to start, 36 had estimates for both teams in v1
and 30 had estimates for both teams in v2.

The one-time **Bet App Sunday corner-alert review** was scheduled for
00:15 Mexico City time on December 7. Its results are recorded below.

#### Live corner market coverage

The user's bookmaker screenshot shows Newcastle vs. Sunderland at 26:14,
with the score 0–0. The **Newcastle - Córners** market shows five Newcastle
corners and over 9.5 at decimal odds of 2.25 as the only visible Newcastle
over line. It requires Newcastle to finish on at least ten corners, five
more than it had at capture. The 6.5, 7.5, and 8.5 lines visible above it
belong to the separate first-half corner market. The upper market heading
and the Sunderland lines are outside the visible area.

Include this case in the weekend review. Compare the nearest stored sample,
the alert target and timing, and the final team and match corner totals.
Report how the existing 5+ team target relates to the Newcastle line shown
at 26:14. The screenshot verifies availability at one instant. Use other
quotes only when the review has a timestamped source for them.

Evaluate a proposed selector for later work. Score active offers for the home
team, away team, and combined match total using the exact scope, period, and
line for each offer. Compare coverage and forecast calibration by market scope
before selecting a default. Record quote time, price, and suspension status
when available. First-half offers use a first-half outcome and forecast
horizon. A single match can have usable offers in more than one market.

The [v3 shadow implementation](2026-12-06-corner-alert-v3.md) records an
initial live quote sample and documents the distinction between provider
coverage and bookmaker screenshots.

### December 5–6 pilot results

The review used half-open midnight-to-midnight windows in
`America/Mexico_City`. Fixtures and pre-match forecasts are grouped by
kickoff date. Live samples, alerts, and delivery attempts are grouped by
their own timestamps. The fixture denominator uses the currently enabled
competitions and fixtures with recorded activity. Some competitions were
enabled during the pilot, so their earlier matches are in the denominator.

The existing fixture importer refreshed 141 fixtures across 21 seasons for
the two dates without issues. A further 67 requests through the existing
statistics importer returned both teams' final corner counts for every
requested regulation fixture with a forecast, sample, or alert. The
remaining nine fixtures in that group already had both totals. The report
uses the existing `compare_corner_forecasts` logic restricted to these two
dates, including the closest paired live sample to minute 60 within minutes
55–65 while the five-corner target remained open.

| Coverage | Sat Dec 5 | Sun Dec 6 | Weekend |
| --- | ---: | ---: | ---: |
| Imported fixtures | 84 | 57 | 141 |
| Fixtures with live samples | 22 | 56 | 78 |
| Live samples saved | 676 | 2,627 | 3,303 |
| v1 pre-match baseline, any side / both sides | 11 / 9 | 46 / 36 | 57 / 45 |
| v2 pre-match baseline, any side / both sides | 6 / 6 | 37 / 30 | 43 / 36 |
| Regulation finishes with both final totals | 24 of 81 | 54 of 54 | 78 of 135 |

| Paired forecast evaluation | Sat Dec 5 | Sun Dec 6 | Weekend |
| --- | ---: | ---: | ---: |
| Pre-match team-side pairs | 12 | 65 | 77 |
| Pre-match MAE, v1 / v2 | 2.986 / 2.986 | 3.062 / 3.062 | 3.050 / 3.050 |
| Live team-side pairs near minute 60 | 9 | 52 | 61 |
| Live Brier score, v1 / v2 | 0.1195 / 0.1195 | 0.1666 / 0.1666 | 0.1597 / 0.1597 |
| Hits among forecasts at or above 65%, each model | 0 of 0 | 10 of 13 | 10 of 13 |

The forecasts were identical on every eligible pair in this sample. v1
had more baseline coverage. The small Saturday cohort and selection for
paired availability limit the scope of the accuracy comparison.

| Alert cohort | Generated | Target reached | Telegram confirmed | Confirmed sends that hit |
| --- | ---: | ---: | ---: | ---: |
| Saturday v1 | 12 | 8 | 1 | 0 |
| Sunday v1 | 23 | 18 | 13 | 11 |
| Sunday v3 | 12 | 8 | 5 | 3 |
| Weekend total | 47 | 34 | 19 | 14 |

All 47 alerts could be graded on the same team or match scope as the
alert. Historical delivery records show zero rejected or uncertain sends.
Saturday's eleven unsent alerts all predated the 14:37 pilot start.
Sunday Telegram delivery resumed around 01:00. All 13 v1 alerts generated
before the 08:54 v3 cutover were delivered. The ten later v1 alerts were
stored for comparison.

The first v3 workflow delivered one of eight alerts. Seven quotes expired
before their first scheduled check. After immediate dispatch went live,
the next four qualifying alerts were all confirmed by Telegram. The four
delivery attempts were recorded 0.035–0.124 seconds after alert creation,
compared with 57.4 seconds for the earlier scheduled v3 delivery. The four
are a small pilot sample. The 12 v3 alerts came from four fixtures, so
multiple alerts share match outcomes.

Beat shows the corner delivery schedule expired at 00:00 on December 7.
The last scheduled Telegram check was at 23:59:13, and the logs show no
Telegram corner task in the five minutes after midnight. The live match
monitor continued. Demo messages are outside the fixture alert totals.

#### Fixture collection gaps

The Saturday worker repeatedly saw two fixtures without local rows at the
time, New England Revolution vs. Columbus Crew (1653974) and Cruz Azul vs.
Toluca (1653455). Both are now present and confirmed finished. The Sunday
logs show one transient fixtures request failure and one partial player
statistics failure. The Sunday fixture without a live sample was
postponed. Three Saturday fixtures and two Sunday fixtures went beyond
regulation or to penalties, and were excluded from regulation scoring.

#### Newcastle market comparison and selector

The closest live record to the screenshot was sample 1345 at 08:26:00,
minute 26, with Newcastle leading corners 5–0 while the score was 0–0.
The v1 Newcastle 5+ alert had already been generated at 08:15:04 and
delivered at 08:15:55. At the screenshot instant, that fixed target had
already been reached. The user-observed team over 9.5 at 2.25 needed five
more Newcastle corners. Both stored pace estimates projected 4.88 more
Newcastle corners at the comparable sample. Rescoring the actual 9.5 line
gives 53.8%, below the v3 pilot's 62% probability gate. Newcastle finished
with 16 corners, Sunderland with zero, and the match with 16 combined.
The screenshot line therefore hit. The separate first-half lines require
first-half settlement.

The first app quote for this fixture was the combined over 11.5 at 1.833
at 08:45:34, minute 45. No v3 alert was recorded for the fixture. Across
Sunday, the app stored 597 quote snapshots across 31 fixtures. The 559
available snapshots included 551 active combined-market quotes on 30
fixtures, 380 of which could be scored. The remaining snapshot statuses
were 27 out of sync, seven blocked, and four stale. The sampled provider
feed returned no home- or away-team lines. The Newcastle screenshot
supplies one timestamped team quote from the user's bookmaker.

A selector can score each active home, away, and combined offer against
its own observed corner count, forecast horizon, and exact line. Combined
quotes were the only confirmed provider coverage in this pilot. Team-market
coverage and calibration need their own recorded quote samples before they
can be compared with combined offers.

### December 7 follow-up pilot

The local corner v3 and yellow-card Telegram schedules resumed at 09:25
Mexico City time. Both expire at 00:00 on December 8. The corner monitor's
regular and priority rounds collect live quotes through the same window.
The yellow-card analysis continues to run independently every minute.
Delivery starts with alerts created after reactivation.

The local database contained nine eligible Monday fixtures. The first
scheduled corner poll after reactivation stored one live sample. Both
delivery workers completed their first scheduled checks with zero sends,
rejections, or uncertain outcomes.

The one-time **Bet App Monday alert review** is scheduled for 00:15 Mexico
City time on December 8. Compare v3 quote coverage, dispatch latency,
delivery outcomes, and final corner results. Report yellow-card forecasts,
alerts, and final card totals by model or regime where data permits. The
review is pending.

### AFC Champions League Elite monitoring

Enable provider competition 17 as a World club cup in the existing import,
weekly refresh, and live monitoring scope. Import fixtures before kickoff
and verify FA Cup coverage in the same local monitor.

Enabled Elite locally. Imported 32 fixtures, collected both teams' corner
and yellow-card totals for 25 finished matches, and created three pre-match
predictions. Verified FA Cup eligibility and 193 stored live samples, with
Guiseley AFC vs. Notts County on the December 7 slate. The 19 focused
catalog, fixture refresh, and live monitor tests passed. Clear the Elite
competition's Active flag in admin to stop its monitoring.

### Forum topic routing

The two alert types can share a Telegram forum supergroup and use separate
message thread IDs. The local env file stores the group and one topic ID
per alert type. Private chat remains available when no forum route is
configured. Text, photo captions, and the fallback text send use the
same thread ID. Delivery deduplication still uses alert and destination
chat. The setup markers were read via Telegram without posting a reply.
Thirteen focused tests passed, including distinct routes and preservation
of the thread when a photo falls back to text.

On December 7, Telegram confirmed one authorized demo in each configured
forum topic. Both returned the expected group and thread, with message IDs
9 and 10. The local Celery worker was recreated and verified to load both
routes. Both live delivery schedules were active after the switch. The
verification used demos and did not wait for a qualifying live alert.
