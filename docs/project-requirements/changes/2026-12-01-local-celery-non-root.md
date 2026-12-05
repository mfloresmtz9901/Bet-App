# Run local Celery services without root

- Date 2026-12-01
- Type hotfix
- Branch `feature/football-catalog-import`
- Status complete

## Requirement and scope

Resolve the Celery worker security warning during local Docker Compose startup.
The baseline worker reported UID, effective UID, GID, and effective GID of zero.

## Acceptance criteria

- The local worker, Beat, and Flower start as a non-root user.
- The worker reaches readiness without Celery's superuser warning.
- Beat stores its PID file in container-local writable storage.

## Implementation

[Local Compose](../../../docker-compose.local.yml) runs the worker, Beat, and
Flower as the image's existing `dev-user`. Docker sets
`no-new-privileges` for these services, including their reloaders and child
processes. Celery's JSON-only settings remain in effect.

The [Beat launcher](../../../compose/local/django/celery/beat/start) uses
`/tmp/celerybeat.pid` so it can start under the non-root user without writing
a PID file into the host checkout. Beat uses its existing database scheduler.
The [build context](../../../.dockerignore) excludes the host virtualenv and
root env file. Rebuild local images to pick up the launcher change.

## Verification

The original Compose startup reproduced Celery's superuser warning.
Compose configuration validation and Beat launcher shell syntax checks passed.

The rebuilt stack started Django, Celery worker, Beat, and Flower. The worker
reported ready, answered a broker ping, and emitted no superuser warning.
All three Celery service containers reported UID/GID 1000 and
`NoNewPrivs: 1` for PID 1. Beat wrote its PID file under `/tmp`.

## Handoff

The fix is verified locally. The verification stack was shut down after checks.
