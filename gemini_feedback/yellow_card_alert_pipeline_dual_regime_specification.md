# Live Football Yellow-Card Alert: Dual-Regime Detection & Diagnostics Spec

## 1. Objective & Architectural Overview

This specification defines the upgraded logic for the live football yellow-card alert pipeline. The goal is to detect matches transitioning from low-card discipline into high-card accumulation fast enough to make an open regulation total of **3+, 4+, or 5+ yellow cards** likely ($\ge 65\%$ probability).

Rather than relying on a fragile minute-60 anchor, the engine evaluates two complementary trigger regimes simultaneously within the 1-minute Celery worker:
* **Regime V2 (Halftime-Anchored Acceleration):** Detects matches that remained disciplined through halftime ($\le 1$ card at start of 2H) and subsequently erupt with a $\ge 2$-card burst over a 12-minute window.
* **Regime V3 (Rolling Calm-Before-the-Storm):** Detects matches anytime between minutes 50 and 82 that transition from a quiet 12-minute baseline ($\le 1$ card at $t - 12\text{m}$) into a $\ge 2$-card burst.

To prevent alert spam, **at most one alert per fixture** is emitted to Telegram, prioritized by the highest open target meeting the probability threshold, while both regimes run in parallel and record full per-gate diagnostics for offline calibration.

---

## 2. Data Ingestion & Hygiene Gates (Gate 1)

On every 1-minute Celery tick, fetch the latest stored snapshot (`current`) and historical snapshots for each active fixture.

### Validation Rules
1. **Freshness:** `now_utc - current.fetched_at <= 300 seconds` (5 minutes).
2. **Match Phase:** Second half active (`period == "2H"` or `45 <= current.minute <= 85`), excluding halftime break (`halftime` / `HT` status).
3. **Payload Completeness:** Both `home_yellow_cards` and `away_yellow_cards` are non-null integers.
   * *Note on Red Cards:* Unless explicitly configured otherwise, verify whether second-yellow reds are counted strictly in `yellow_cards` by the feed provider to maintain consistency with historical regulation totals.
4. **Monotonicity Guard:** Across the ordered snapshot history `[s_0, s_1, ..., current]`, neither `home_yellow_cards` nor `away_yellow_cards` may decrease (`s[i].home_yc >= s[i-1].home_yc` and `s[i].away_yc >= s[i-1].away_yc`). If a count drops (feed correction), halt evaluation for that tick and log `NON_MONOTONIC_COUNTS`.
5. **Target Availability:** `total_yc = current.home_yc + current.away_yc`. If `total_yc >= 5`, all targets (`3+`, `4+`, `5+`) are already met; exit early (`ALL_TARGETS_ALREADY_MET`).

---

## 3. Dual-Regime Trigger Logic (Gates 2 & 3)

If Gate 1 passes, evaluate **Regime V2** and **Regime V3** independently. A fixture passes Gate 3 if **either** V2 or V3 triggers.

### 3.1 Regime V2: Halftime Anchor + 12-Minute Burst
* **Active Evaluation Window:** `52 <= current.minute <= 85`
* **Anchor Selection (`anchor_v2`):**
  * Query snapshots for the fixture where `45 <= snap.minute <= 50` (or the earliest valid second-half snapshot prior to minute 52).
  * Select the **latest** snapshot in that window where `(snap.home_yc + snap.away_yc) <= 1`.
  * *Failure state:* If no such snapshot exists, V2 fails with `V2_NO_QUIET_HT_ANCHOR`.
* **Burst Evaluation:**
  * Find the earliest valid snapshot `lookback_v2` such that `lookback_v2.minute >= max(anchor_v2.minute, current.minute - 12)` and `lookback_v2.minute < current.minute`.
  * Require `delta_v2 = current.total_yc - lookback_v2.total_yc >= 2`.

### 3.2 Regime V3: Rolling Calm-Before-the-Storm
* **Active Evaluation Window:** `50 <= current.minute <= 82`
* **Lookback & Quiet Baseline (`lookback_v3`):**
  * Find the earliest valid snapshot `lookback_v3` in the window `[current.minute - 12, current.minute - 1]`.
  * Require `lookback_v3.total_yc <= 1` (the match was still quiet 12 minutes ago).
  * *Failure state:* If `lookback_v3.total_yc > 1`, V3 fails with `V3_BASELINE_NOT_QUIET`.
* **Burst Evaluation:**
  * Require `delta_v3 = current.total_yc - lookback_v3.total_yc >= 2`.

### 3.3 Context Filter (Optional / Configurable Flag)
* **Score Differential Gate (`MAX_GOAL_DIFF = 2` default, `1` strict):**
  * Compute `goal_diff = abs(current.home_goals - current.away_goals)`.
  * Tag `is_competitive = (goal_diff <= MAX_GOAL_DIFF)`. Log this state even if not enforced as a hard drop initially, allowing replay segmentation between tight games and blowouts.

---

## 4. Probability Model & Target Selection (Gate 4)

When V2 and/or V3 triggers, compute the end-of-regulation (minute 90) probability for each open target $T \in \{3, 4, 5\}$ where $T > \text{current.total\_yc}$.

### 4.1 Blended Pace Calculation
1. **Remaining Time:**
   $$t_{\text{rem}} = \max(1, 90 - \text{current.minute})$$
   *(Note: Standardize on 90.0 regulation minutes to match the historical dataset's regulation-finish labels).*
2. **Burst Rate ($\lambda_{\text{burst}}$):**
   $$\Delta t_{\text{obs}} = \max(3, \text{current.minute} - \text{active\_lookback.minute})$$
   $$\lambda_{\text{burst}} = \frac{\Delta \text{cards}}{\Delta t_{\text{obs}}}$$
3. **League Baseline Rate ($\lambda_{\text{league}}$):**
   * Fetch 5–20 completed same-season league fixtures with confirmed regulation finishes.
   * $\lambda_{\text{league}} = \frac{\text{mean\_regulation\_yc}}{90.0}$.
   * If fewer than 5 historical fixtures exist, fall back to a global prior (e.g., `3.8 / 90.0`) and flag `LOW_HIST_SAMPLE`.
4. **15-Minute Prior Blending:**
   * Weight the burst pace over $t_{\text{rem}}$ against 15 minutes of league-average pace:
   $$\lambda_{\text{blended}} = \frac{(t_{\text{rem}} \cdot \lambda_{\text{burst}}) + (15 \cdot \lambda_{\text{league}})}{t_{\text{rem}} + 15}$$
   $$\mu_{\text{rem}} = \lambda_{\text{blended}} \cdot t_{\text{rem}}$$

### 4.2 Poisson Evaluation & Thresholding
* Needed cards for target $T$: $k = T - \text{current.total\_yc}$.
* Probability of reaching at least $T$ cards by minute 90:
  $$P(X \ge k) = 1 - \sum_{i=0}^{k-1} \frac{e^{-\mu_{\text{rem}}} \mu_{\text{rem}}^i}{i!}$$
* **Dynamic / Regime Threshold Check:**
  * Default threshold: `MIN_PROB = 0.65`.
  * *Calibration safeguard:* Because V3 can fire as early as minute 50 ($t_{\text{rem}} = 40$), support an optional early-window buffer: `required_prob = 0.70 if current.minute < 60 else 0.65`.
* **Selection:** Pick the **highest** target $T \in \{5, 4, 3\}$ where $P(X \ge k) \ge \text{required\_prob}$.

---

## 5. Alert Deduplication & Telegram Delivery Gate (Gate 5)

1. **Idempotency Lock:** Acquire a Redis lock / DB unique constraint on `(fixture_id, "yellow_card_alert")` so only one alert is ever created per fixture. Record which regime(s) triggered it (`trigger_source`: `"V2"`, `"V3"`, or `"V2+V3"`).
2. **Pre-Send Verification (Telegram Worker):**
   * Re-query the latest fixture snapshot right before dispatching the HTTP request to Telegram.
   * Verify `now_utc - latest.fetched_at <= 300s`.
   * Verify `latest.total_yc < selected_target` (if a card already landed during queue latency and closed the target, abort send and log `TELEGRAM_TARGET_CLOSED`).
   * Verify `latest.minute <= 88` (prevent sending an alert at minute 89+ when markets are suspended).

---

## 6. Per-Gate Structured Diagnostics Schema

Every Celery evaluation tick for a live second-half fixture must emit a structured log/DB record (`alert_eval_diagnostics`) so drop-offs can be queried across fixtures.

### Diagnostic Enum (`gate_status`)
* `DROP_STALE_OR_INVALID_SAMPLE`
* `DROP_NON_MONOTONIC`
* `DROP_OUTSIDE_ACTIVE_MINUTES`
* `DROP_ALL_TARGETS_MET`
* `DROP_NO_TRIGGER_V2_OR_V3`
* `DROP_PROBABILITY_BELOW_THRESHOLD`
* `DROP_DUPLICATE_FIXTURE_ALERT`
* `ALERT_CREATED`
* `TELEGRAM_SENT`
* `TELEGRAM_ABORTED_TARGET_CLOSED`
* `TELEGRAM_ABORTED_STALE`

### Structured Payload Fields
```json
{
  "fixture_id": 123456,
  "league_id": 39,
  "evaluated_at": "2026-12-06T18:14:00Z",
  "sample_age_sec": 42,
  "match_minute": 64,
  "score_home": 1,
  "score_away": 1,
  "yc_home": 2,
  "yc_away": 1,
  "yc_total": 3,
  "v2_status": "PASS",
  "v2_anchor_min": 47,
  "v2_anchor_yc": 1,
  "v2_lookback_min": 53,
  "v2_delta": 2,
  "v3_status": "FAIL_BASELINE_NOT_QUIET",
  "v3_lookback_min": 53,
  "v3_lookback_yc": 2,
  "v3_delta": 1,
  "highest_open_target": 4,
  "cards_needed": 1,
  "blended_rate_per_min": 0.092,
  "hist_fixtures_used": 14,
  "calculated_prob": 0.714,
  "required_prob": 0.65,
  "gate_status": "ALERT_CREATED"
}
```

---

## 7. Implementation Checklist for Codex

When implementing this specification in the codebase, structure the changes into four clean modules:

1. **`rules/yellow_card_regimes.py` (Pure Functions):**
   * Implement `evaluate_v2_regime(snapshots, current)` and `evaluate_v3_regime(snapshots, current)` as deterministic, side-effect-free functions operating on a sorted list of snapshot dataclasses.
   * Implement `compute_poisson_target_probs(current, burst_delta, burst_minutes, league_avg_yc, targets=(3, 4, 5))`.
2. **`tasks/yellow_card_monitor.py` (Celery Integration):**
   * Wire the pure functions into the 1-minute Celery task.
   * Persist the structured diagnostic payload on every tick (or batch-insert per run) and enforce the single-alert-per-fixture lock.
3. **`notifications/telegram_dispatcher.py` (Pre-Flight Guard):**
   * Add the freshness (`<= 300s`), minute (`<= 88`), and open-target (`latest.total_yc < alert.target`) re-check immediately prior to sending the Telegram message, updating the diagnostic record with `TELEGRAM_SENT` or `TELEGRAM_ABORTED_*`.
4. **`scripts/replay_yellow_cards.py` (Offline Backtest & Cadence Isolation Harness):**
   * Load historical fixture snapshot histories and final regulation card counts.
   * Run side-by-side simulations comparing:
     * **Legacy Baseline** (min 60 anchor, 10m lookback)
     * **V2 Only** (HT anchor, 12m lookback)
     * **V3 Only** (Rolling 12m lookback)
     * **Dual V2+V3** (Combined production candidate)
   * Output per-variant: `total_fixtures`, `alerts_triggered`, `hit_rate` (`final_regulation_yc >= target`), `brier_score`, `avg_trigger_minute`, and `gate_dropoff_counts`.
