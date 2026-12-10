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
production deployment, or AWS services. Do not expose the current web app to
the public internet. AWS hosting and its security controls are a later
milestone.

Nutrition calculation is implemented and used during recipe processing, but
its current results are preliminary. Ingredient matching and quantity
conversion are incomplete; totals must not be treated as reliable weekly
planning values until the nutrition-quality work is completed.

## Verification

Latest local checks on the feature branch:

- `.venv\Scripts\python -m pytest` — 149 passed; 73.34% coverage (70% floor).
- `.venv\Scripts\python -m ruff check code tests` — passed.
- `.venv\Scripts\python -m ruff format --check code tests` — passed.
- `.venv\Scripts\python -m ty check` — passed.

The test suite does not yet directly exercise `calculate_nutrition.py` (11%
module coverage) or the FastAPI routes (`webapp.py`, 0% module coverage).
These components are early-stage: the nutrition calculator has known
accuracy limitations, and the web app is a local read-only skeleton with no
authentication. These limitations are explicit and are not represented as
production-ready behavior.

## Before merge

- Update the feature branch with the latest `master`.
- Ensure `code/config.yaml` is not included in the PR; use the tracked
  `code/config.example.yaml` and the local, ignored `.env`.
- Remove personal paths from the feature branch's earlier commit history
  before publishing the PR. This requires a deliberate history rewrite and a
  coordinated force-push; do not rewrite shared history without first
  confirming the remote branch is safe to replace.
- Re-run the checks above on the final PR branch.
