# Continuous Telegram alerts and daily pilot report

- Date 2026-12-07
- Type feature
- Branch `feature/prepare-semi-prod`
- Status complete

Keep corner and yellow-card alerts available throughout the day. Schedule
a single report for December 8 Mexico City time after the date has closed.
Report confirmed deliveries and settled outcomes separately.

Continuous delivery preserves the active v3 corner version, yellow-card
rules, forum topic routes, and previous activation timestamps. The local
enabled delivery tasks and corner market monitor now have no midnight
cutoff. For another environment, install corner delivery with
`--alert-version v3 --install-schedule` and yellow-card delivery with
`--install-schedule --continuous`. The local process still depends on
Docker and the host staying up.

The one-off Celery report for December 8 is set for December 9 at 00:10
America/Mexico_City. It grades confirmed sends to the configured group,
using finalized regulation team or match totals as required for each target.
It attempts to fill missing statistics for known regulation finishes.
Unsettled alerts stay pending and are excluded from hit-rate denominators.
Read or rerun with `just manage report_telegram_alerts --date 2026-12-08`.
The one-off task returns its result to Celery and logs it through the worker.

Ruff and nine focused tests passed. Local worker logs confirmed successful
delivery checks and report-task registration. Beat verified the two
non-expiring delivery tasks and the enabled one-off report. The December 7
read found older-route sends and no confirmed sends to the configured group.
The December 8 results are pending the scheduled run.
