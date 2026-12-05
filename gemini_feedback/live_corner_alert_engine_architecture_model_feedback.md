# Live Corner Alert Engine — Technical Review & Next-Iteration Spec

- **Date:** 2026-12-05
- **Context:** Post-pilot review of `feature/football-statistics-import` and `monitor_football_corners`
- **Target Audience:** Engineering / Codex implementation

---

## 1. Architectural Strengths to Preserve

The current pipeline provides a reliable, cost-controlled ingestion layer. Maintain the following patterns without regression:

- **Adaptive Polling & Batching:** The 3-minute discovery cadence paired with 1-minute expedited polling (batched up to 20 fixture IDs) only for fixtures meeting the 65% threshold effectively optimizes API-Football quota while keeping live latency low.
- **State Separation & Locking:** Keeping `MatchAnalysisSnapshot` separate from raw provider payloads, preserving `0` vs. `null` semantics, and guarding scheduled runs with PostgreSQL advisory locks prevents data corruption and overlapping workers.
- **Replay-Ready Persistence:** Capturing raw events, lineups, player totals, and rivalry metadata during live polls—even before assigning weights—ensures full replay capability for offline backtesting.

---

## 2. Strategic Context: Progressive Self-Hosted Baseline Accumulation

- **Current Approach:** Using a 15-day lookback window during initial bootstrapping while populating our own PostgreSQL database directly from ongoing fixture ingestion rather than pulling pre-computed external analytics.
- **Implication for Implementation:**
  - Keep the 15-day lookback active as a **bootstrap fallback** while local historical depth is shallow.
  - Design the baseline query layer to **transition automatically from calendar-day lookbacks to match-count windows** as local finalized records accumulate per team.

---

## 3. Recommended Improvements & Action Items

### Priority 1: Progressive Match-Count Baselines & Venue Splits
- **Problem:** A fixed 15-calendar-day window yields only 2–3 fixtures per team (or 0 during international breaks) and blends home/away profiles together.
- **Required Change:**
  1. Update baseline calculation in `analyze_football_matchday` to query the **last $N$ finalized local league matches** per team (target: $N = 8$ overall, or $N = 5$ split by venue: Home `Corners For` + Away `Corners Conceded`), falling back to the 15-day window only when local match count $< 3$.
  2. **Exclude Extra Time Contamination:** Filter baseline historical queries to 90-minute regulation results (`elapsed <= 90` / exclude `AET` and `PEN` statuses) so 120-minute cup fixtures do not inflate the 60-minute Poisson prior.

### Priority 2: Game-State Multipliers on $\lambda_{\text{remaining}}$
- **Problem:** Blending a static 60-minute prior with a recent 10–20 minute corner rate assumes constant play intensity regardless of scoreline or red cards.
- **Required Change:** Apply contextual multipliers to the remaining expected corner rate ($\lambda_{\text{remaining}}$) inside `monitor_football_corners` using the live fixture state already captured in each sample:
  - **Scoreline Pressure Multiplier:**
    - Apply `1.25x` to `1.35x` when a pre-match favorite (higher pre-match corner baseline or pre-match odds favorite) is **tied or trailing by 1 goal** at `elapsed >= 60`.
    - Apply `0.65x` to a team leading by **2 or more goals** at `elapsed >= 65`.
  - **Red Card Multiplier:**
    - Apply `1.30x` to the opposing team's $\lambda_{\text{remaining}}$ when the defending side receives a red card.
    - Apply `0.50x` to the penalized team's $\lambda_{\text{remaining}}$.
  - Store the applied multiplier(s) on the forecast/sample record so replay analysis can tune weights independently of raw rates.

### Priority 3: "Near-Miss" Pressure Index (Rolling Window Diffing)
- **Problem:** Relying solely on recent corner counts treats high-pressure, zero-corner spells (e.g., repeated blocked shots and goalkeeper saves) as low momentum, delaying alerts until after a corner cluster has already started.
- **Required Change:**
  1. Ingest and persist `Blocked Shots` and `Shots insidebox` alongside existing `Shots on Goal` and `Corner Kicks` in the shared `/fixtures/statistics` mapper.
  2. Compute rolling 10–15 minute deltas (`delta_blocked_shots`, `delta_shots_on_goal`) across consecutive `MatchAnalysisSnapshot` / live poll records.
  3. When a team logs $\ge 3$ combined `Blocked Shots + Shots on Goal` in the rolling window with `0` corners gained in that same window, boost the short-term pace weight (or apply a `1.15x` pressure modifier) rather than allowing the zero-corner window to pull $\lambda_{\text{remaining}}$ down.

### Priority 4: Convert "Missed 1 of Last 2" from Blocking Gate to Metadata
- **Problem:** Gating alerts on a binary 2-match historical miss suppresses valid alerts for teams on sustained high-corner runs and introduces small-sample variance.
- **Required Change:**
  - Remove the recent-results check as a hard suppression gate in the alert trigger condition (or replace the suppression gate with a **Live Deficit Check**, e.g., `expected_corners_at_minute - actual_corners >= 1.5`).
  - Retain the `missed_line_last_2` boolean as an **informational field on the alert record** so its true predictive lift can be evaluated across historical replays.

---

## 4. Implementation Checklist for Codex

- [ ] **Stats Mapper:** Extend `/fixtures/statistics` mapping to capture `Blocked Shots` and `Shots insidebox` (preserving `0` vs. `null`).
- [ ] **Baseline Query (`analyze_football_matchday`):**
  - [ ] Exclude `AET` / `PEN` fixtures from baseline averages.
  - [ ] Implement progressive match-count query (last $N$ finalized matches, Home/Away split when sample size permits, 15-day fallback during early data accumulation).
- [ ] **Forecast Model (`monitor_football_corners`):**
  - [ ] Add scoreline and red-card multipliers to $\lambda_{\text{remaining}}$ and persist applied multiplier factors for replay.
  - [ ] Compute rolling 10–15 minute `Blocked Shots + Shots on Goal` deltas between snapshots to prevent zero-corner pressure spells from depressing live pace.
- [ ] **Alert Rules & Replay Schema:**
  - [ ] Decouple `missed_line_last_2` from blocking alert creation; persist it as a diagnostic attribute on the alert model.
  - [ ] Ensure all new multiplier and pressure-delta fields are covered in isolated PostgreSQL tests and visible in Django admin.
