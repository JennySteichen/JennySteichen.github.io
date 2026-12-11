# Recipe Project

Local tools for ingesting recipe files, reviewing and consolidating duplicate
recipes, and browsing the resulting collection.

## Current capabilities

- Read recipe formats enabled in `code/config.yaml`.
- Parse one or more recipes per source file, normalize ingredients, infer
  dietary tags, and validate recipe JSON against `code/recipe_schema.json`.
- Calculate preliminary per-serving nutrition estimates from the local USDA
  FoodData Central index. Ingredient matching and quantity conversion are
  incomplete, so the results are not yet reliable enough for menu planning.
- Compare recipes across supported local files, report likely duplicates, and
  consolidate approved matches while preserving source references.
- Import recipe JSON into SQLite and browse recipe lists and details with a
  read-only local FastAPI application.

See [Plan_Log.md](../docs/Plan_Log.md) for implementation status and known
limitations.

## Not included yet

- HTML/RTF ingestion, menu generation, grocery lists, or a family-facing
  release.
- Authentication, recipe editing, uploads, or sharing in the web app.
- Public hosting. The unauthenticated web app is local-only; keep it bound to
  `127.0.0.1`.
- Reliable nutrition totals for all recipes. Ingredient matching, quantities,
  units, and serving counts still need quality improvements.

## Setup

Run from `recipe_project/`:

- Create the environment: `python -m venv .venv`
- Install runtime and development tools:
  `.venv\Scripts\python -m pip install -r requirements-dev.txt`
- Copy `code/config.example.yaml` to `code/config.yaml`.
- Copy `.env.example` to `.env`, then set `RECIPE_DIR` and `JSON_RECIPE_DIR`
  to local directories. Set `LIBREOFFICE_PATH` and `TESSERACT_PATH` if those
  programs are installed.

`code/config.yaml` and `.env` are local-only and must not be committed.

## Logging

Operational messages use Python's standard `logging` module. The configured
`logging.level` controls the minimum severity; messages are written to the
console and to a rotating local log at `data/logs/recipe_project.log` (5 MiB
per file, with three backups). The `data/` directory is gitignored. Logs can
include local file paths, so keep them local and do not commit them.

## Tests and checks

Run from `recipe_project/`. Standards:
[docs/CODE_STANDARDS.md](../docs/CODE_STANDARDS.md).

```powershell
.venv\Scripts\python -m pytest
.venv\Scripts\python -m ruff check code tests
.venv\Scripts\python -m ruff format --check code tests
.venv\Scripts\python -m ty check
```

## Run locally

From `recipe_project/code/`, with the project environment and local config set:

```powershell
..\.venv\Scripts\python.exe -m uvicorn webapp:app --reload --host 127.0.0.1
```

Open `http://127.0.0.1:8000/`. The web app is read-only and unauthenticated;
do not expose it to a network or deploy it publicly.
