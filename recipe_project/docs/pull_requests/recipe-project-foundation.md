# Draft pull request: Recipe project foundation

**Target branch:** `master`  
**Status:** Draft description; update the test results after the final PR
branch is prepared.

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

- `.venv\Scripts\python -m pytest` — 151 passed; 73.66% coverage (70% floor).
- `.venv\Scripts\python -m ruff check code tests` — passed.
- `.venv\Scripts\python -m ruff format --check code tests` — passed.
- `.venv\Scripts\python -m ty check` — passed.

The test suite does not yet directly exercise `calculate_nutrition.py` (11%
module coverage) or the FastAPI routes (`webapp.py`, 0% module coverage).
These components are early-stage: the nutrition calculator has known
accuracy limitations, and the web app is a local read-only skeleton with no
authentication. These limitations are explicit and are not represented as
production-ready behavior. Runtime messages use standard-library logging to
the console and a rotating local file at `data/logs/recipe_project.log`; this
directory is gitignored, and the configured severity comes from
`logging.level`.

## Suggested GitHub PR title

Add local recipe processing and read-only browsing foundation

## Additional checks recommended before merge

- Test setup from a clean clone using only the tracked example configuration
  and disposable recipe/database fixtures.
- Manually verify recipe list, recipe detail, and unknown-recipe `404`
  behavior while bound to localhost.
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
- [x] Test coverage is above 70%.
- [x] Documentation represents the current code and its release boundary.
- [x] No real recipe collection files or credentials are included in the PR.
- [x] The unauthenticated app is explicitly local-only; public deployment is
  blocked until authentication and authorization exist.
- [x] Current docs and sample configuration use generic/environment
  placeholders instead of personal paths.
- [x] Personal paths are scrubbed from all commits reachable from the local
  feature branch.
- [ ] Rewritten history is force-pushed to update
  `origin/feat/recipe_project`.
- [ ] Keep `backup/master-before-portfolio-update` local only or scrub it
  separately; it still reaches the original path-bearing commit.
- [x] Runtime messages use logging instead of `print()` and are written to
  the console and an ignored rotating log file.
- [ ] The feature branch includes the latest `master` and checks are rerun.
- [ ] Manually smoke-test local recipe-list and recipe-detail pages using a
  disposable database.
- [x] `git diff --check` passes.
