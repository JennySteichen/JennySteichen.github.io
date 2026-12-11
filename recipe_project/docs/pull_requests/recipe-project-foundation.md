# Draft pull request: Recipe project foundation

**Target branch:** `master`  
**Status:** Ready to open; the automated route smoke test passes.

## Summary

Add the first local recipe-processing and browsing foundation:

- Parse supported local recipe files into validated recipe JSON.
- Normalize ingredients and infer dietary tags.
- Calculate preliminary nutrition estimates from the local USDA FoodData
  Central index.
- Find and consolidate duplicate local recipes while preserving source
  references and review decisions.
- Import recipe JSON into SQLite and browse the local collection with a
  read-only FastAPI interface.

This is a local development foundation, not a hosted family release.

## Scope and release boundary

Included: local ingestion, recipe parsing and deduplication, SQLite import,
and read-only recipe list/detail pages.

Not included: authentication, family accounts, uploads, edits, sharing,
production deployment, or AWS services. The lack of authentication is
intentional for this local-only placeholder; it is not currently used by
family members and must not be exposed to a network or public internet.
Authentication and authorization must be implemented before public AWS
deployment.

Nutrition calculation is implemented and used during recipe processing, but
its current results are preliminary. Ingredient matching and quantity
conversion are incomplete; totals must not be treated as reliable weekly
planning values until the nutrition-quality work is completed.

## Verification

Latest local checks on the feature branch:

- `.venv\Scripts\python -m pytest` — 152 passed; 76.38% coverage (75% floor).
- `.venv\Scripts\python -m ruff check code tests` — passed.
- `.venv\Scripts\python -m ruff format --check code tests` — passed.
- `.venv\Scripts\python -m ty check` — passed.

The test suite does not yet directly exercise `calculate_nutrition.py` (11%
module coverage). The FastAPI route smoke test covers 100% of `webapp.py` and
uses TestClient with a disposable SQLite database to check the root redirect,
recipe list, recipe detail, and unknown-recipe `404`. This exercises the app
in-process; it does not check browser layout or a live Uvicorn listener. The
nutrition calculator has known accuracy limitations, and the web app remains
a local read-only skeleton with no authentication; neither is represented as
production-ready behavior. Runtime messages use standard-library logging to
the console and a rotating local file at `data/logs/recipe_project.log`; this
directory is gitignored, and the configured severity comes from
`logging.level`.

## Suggested GitHub PR title

Add local recipe processing and read-only browsing foundation

## Additional checks recommended before merge

- Test setup from a clean clone using only the tracked example configuration
  and disposable recipe/database fixtures.
- Optionally verify the pages in a browser with Uvicorn bound to localhost;
  automated route behavior is covered by `tests/webapp_routes_test.py`.
- Add CI to run pytest, Ruff check/format, and `ty` on future PRs.

## Suggested GitHub PR description

This PR adds a local recipe-processing foundation and a read-only browser.
It is not a family-facing or hosted release. Nutrition estimates are
preliminary and are not ready for weekly menu planning. The web app has no
authentication by design and must remain bound to localhost; public deployment
is blocked until authentication and authorization are implemented.

## Pre-PR checklist

- [x] Ruff Check passes.
- [x] Ruff Formatting check passes.
- [x] `ty` check passes.
- [x] Test coverage is above 75%.
- [x] Documentation represents the current code and its release boundary.
- [x] No real recipe collection files or credentials are included in the PR.
- [x] The unauthenticated app is explicitly local-only; public deployment is
  blocked until authentication and authorization exist.
- [x] Current docs and sample configuration use generic/environment
  placeholders instead of personal paths.
- [x] Personal paths are scrubbed from all commits reachable from the local
  feature branch.
- [x] Rewritten history is force-pushed to update
  `origin/feat/recipe_project`.
- [x] `backup/master-before-portfolio-update` remains local-only; it still
  reaches the original path-bearing commit but is not published.
- [x] Runtime messages use logging instead of `print()` and are written to
  the console and an ignored rotating log file.
- [x] The feature branch includes the latest `master` and checks are rerun
  (0 commits behind `origin/master`).
- [x] Automated route smoke test checks root redirect, recipe list, recipe
  detail, and unknown-recipe `404` using a disposable SQLite database.
- [x] `git diff --check` passes.
