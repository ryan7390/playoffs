# Development workflow

Use `main` as the single permanent development and production branch. Work in the existing checkout. Prefer direct commits whenever the environment supports them. Avoid creating feature branches, worktrees or pull requests. If the platform supplies a task checkout, use it without creating another.

Publish completed implementation requests by default. Commit and push directly to `main`, then verify the automatic Cloud Run deployment. Follow the user's scope for local-only, preview-only, or read-only requests. The workflow requires no separate code review, pull request or deployment approval.

## Development and testing

- Use mocked ESPN responses for development and automated tests. Keep production cookies (`ESPN_S2` and `SWID`) in Google Cloud Secret Manager. Keep credentials out of source, fixtures, logs, shared scenarios and browser code. Use live ESPN access only for an explicitly authorized integration check.
- Run relevant automated tests before publishing when practical. Add a focused regression case when it helps verify a fix. Fix regressions discovered in the change and rerun the affected checks.
- Prioritize statistical accuracy. Distinguish exact scenario shares, simulation estimates and ESPN's published odds. Check standings, PF tiebreakers, clinching and seed distributions when changing the calculator.
- Prioritize mobile usability, performance and maintainability. Exercise changed interactions at a phone viewport and use WebKit for Safari-specific changes when available.
- Keep Google Cloud infrastructure and operating costs minimal. Reuse existing services and dependencies when they meet the need.

## Completion and rollback

Summarize completed changes, checks run and their results, and any outstanding issues or untested behavior. For a source rollback, use Git history to identify and revert the offending commit on `main`. For an urgent authorized production rollback, route traffic to a known-good Cloud Run revision and reconcile `main` so the next automatic deployment keeps the fix.
