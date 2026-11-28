# Repair Django CI test failures

- Date 2026-11-28
- Type hotfix
- Branch `docs/shared-agent-workflow`
- Status complete

## Requirement and scope

Fix the Django test failures reproduced on PostgreSQL at commit `38d1876`.
The baseline had 21 failures and 14 setup errors.

## Acceptance criteria

- [x] All 55 existing tests pass against a fresh PostgreSQL database.
- [x] Django detects zero pending model changes and the Ruff checks pass.

## Implementation

- The [user factory](../../../bet_app/apps/users/tests/factories.py) and
  [profile view](../../../bet_app/apps/users/views.py) use the model's first and
  last name fields. The [model](../../../bet_app/apps/users/models.py) resolves
  its detail URL for profile redirects.
- The URL configuration mounts the [shared Ninja API](../../../config/api.py).
  It serves the documented `/api/users/` routes and the existing `/api/auth/`
  paths. API docs require staff access. User PATCH handlers persist username
  and email, and login and registration explicitly opt out of session auth.
- [Django admin](../../../bet_app/apps/users/admin.py) registers the user model
  with its existing forms and Django's standard admin permissions. The add
  form collects the required unique email.
- The [match statistics test](../../../bet_app/apps/matches/tests.py) uses an
  invalid side that fits the column width, so PostgreSQL reaches the check
  constraint.

## Verification

- `makemigrations --check` found zero changes. `migrate --noinput` succeeded.
- `pytest --tb=short` passed all 56 cases on fresh PostgreSQL 14 with Python
  3.13. The extra case verifies login at the existing `/api/auth/login/` path.
- `ruff check .` and `ruff format --check .` passed.
- Pre-commit passed on modified tracked files.

## Handoff

The changes are verified locally. GitHub Actions will verify the branch after
the changes are pushed.
