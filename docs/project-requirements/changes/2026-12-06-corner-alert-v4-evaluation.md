# Corner alert v4 evaluation workflow

- Date 2026-12-06
- Type feature
- Proposed implementation branch `feature/corner-alert-v4`
- Status planned for discussion

## Requirement and scope

Use the v3 pilot to measure forecast calibration, live quote availability,
and simulated returns before choosing what v4 should change. Grade each pick
against the exact fixture, team or match scope, period, and line quoted at
the time. For full-time half-point overs, settle on finalized regulation
corner totals, including stoppage time.

## Acceptance criteria

- [ ] Report each metric with its denominator, distinct fixture count, and
  missing-data categories. Use the production alert deduplication rule in
  the replay and account for repeated observations within a fixture.
- [ ] Build the comparison from timestamped observations and finalized
  results. Run candidate rules on the same held-out fixtures and times.
- [ ] Identify which conclusions are supported and which require better
  provider coverage, delivery evidence, or minute-level data.

## Review workflow

1. **Calibration.** Group scored offers by predicted probability and show
   the mean prediction, observed hit rate, sample size, and uncertainty in
   each group. For the group around 65%, compare its actual mean forecast
   with its hit rate. Report Brier score across all scorable quotes and show
   the delivered-alert subset as an operational check. If both over and under
   prices are captured, compare with the market's margin-adjusted probability
   for the same quote. Use fixture-level resampling for uncertainty when
   multiple lines or timestamps from a fixture are included.
2. **Quoted odds and availability.** Report mean and median decimal odds,
   spread, and the share within the proposed 1.75–2.05 band. Separate home,
   away, and combined markets. Measure quote age at signal and dispatch, and
   the percentage of quotes still open at a simulated entry delay. Record the
   exact bookmaker only when the source identifies it. Replay the same line
   and scope at the later timestamp and mark missing quotes as unobserved.
   The 1.75–2.05 band is a descriptive benchmark. Assess the modeled edge
   against each actual price.
3. **Suspension and dispatch.** Use all otherwise eligible signals with
   known market status as the denominator. Report fixture-level blocking
   and individual line suspension. Also report missing, stale, and changed
   quotes, plus signal-to-attempt latency and Telegram delivery outcomes.
   Recheck the exact market at dispatch when feasible and preserve the
   result even if sending is skipped. Attach a cause such as VAR, penalty,
   or corner only when timestamped evidence supports it. Use unknown when
   the feed gives a status without a reason.
4. **Minute-bucket simulated ROI.** Compare 55–68, 69–74, and 75–81 on the
   currently observable window. Add minute 82 to the late bucket after
   collecting shadow observations there. Use one unit per simulated entry,
   actual captured entry prices, and the exact settled outcome. A win earns
   decimal odds minus one and a loss costs one unit. Divide net units by
   units staked. Report skipped entries, signal counts, unique fixtures,
   and uncertainty by bucket. Compare quote-time and delayed-entry results
   from the same signals where both prices are observed. Test a stoppage-time
   forecast using only information available at the alert minute. Use actual
   stoppage time for settlement and retrospective diagnostics.

## Evidence and verification

Reuse the [v3 quote snapshots and alert records](../../../bet_app/apps/matches/models.py)
and [Telegram delivery attempts](../../../bet_app/apps/matches/telegram_alerts.py).
The current capture window ends at minute 81 and the pace calculation uses
90 minutes as its forecast horizon. Market snapshots record quote status,
price, and provider timestamp. The send path can skip an old or superseded
quote without storing an attempt. The review needs evidence for these skipped
signals and timestamped repricing before estimating dispatch-time market
availability or delayed-entry ROI. See the [v3 change record](2026-12-06-corner-alert-v3.md).

## Handoff

Agree on the entry-delay scenario and sample needed for a useful comparison.
Collect any missing quote and dispatch evidence, then freeze the analysis
rules before scoring a later set of fixtures. Use the results to decide
whether v4 should change calibration, market selection, or alert timing.
