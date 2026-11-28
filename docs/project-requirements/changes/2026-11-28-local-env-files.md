# Keep local environment files out of Git

- Date 2026-11-28
- Type hotfix
- Branch `main`
- Status complete

## Requirement and scope

Untrack local environment files and preserve existing local configuration.
Keep fresh checkouts and CI able to start Docker Compose.

## Acceptance criteria

- [x] Git ignores both local environment files and their contents stay intact.
- [x] Local setup instructions and CI use versioned templates.

## Implementation

The ignore rules cover local env files and allow the two example files.
Git's index drops the real files while preserving the existing working copies.
The CI pytest job creates its env files from the examples before using Compose.
The development guide documents first-time setup.

## Verification

- `git ls-files` returned no entries for the real env files.
- `git check-ignore` matched both local env files. Both still exist on disk.
- `docker compose config -q` passed for the local and docs configurations
  using fresh copies of the templates.

GitHub Actions will verify the CI setup after the changes are pushed.
