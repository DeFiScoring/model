# Repository bootstrap

The repository was empty when #2 started: no branch and no commit. Checked on 2026-12-24.

1. Commit `15e6bab` on `main` holds only `README.md` and `.gitignore`. A pull request needs a base branch, so this one commit was pushed directly. The owner had assigned initialization to this session.
2. Everything else arrives by pull request and needs a person to merge it.
3. Other sessions branch from `main`, or from the open foundation pull request while it is under review.

No branch protection was visible to the session at that time. The owner should require the `Check` and `Website lock` jobs and one approval on `main`.

## Clean build

```bash
npm ci
```

```bash
npm run check
```

Both work without a website clone. The second runs offline. Dependencies install without their scripts, at the versions in `package-lock.json`.

## Roll back

Revert the pull request that introduced the change. No step here creates external state.
