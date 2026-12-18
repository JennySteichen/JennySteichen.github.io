# Code Standards

Standards for Python projects. They live here in `recipe_project` for now; they are written so
they can be copied to other projects later. Tool settings live in the project's `pyproject.toml`.

**Status key:** ✅ in place · 🟡 in place with a baseline still to burn down · ⏳ not yet adopted

---

## 1. Environment

- One virtual environment per project, at the project root: `<project>/.venv/` (gitignored). ✅
- **Python version:** the oldest version the project supports is the one it is tested on. Set
  `requires-python` and ruff's `target-version` to it, and run CI on it (recipe_project: 3.14).
  Raise all three together; don't claim versions that no check runs. ✅
- Dependencies in `pyproject.toml`: runtime packages under `dependencies`, development tools under
  the `dev` extra. The project installs itself in editable mode, so the code is importable as
  `astras_recipe_app`. ✅
- Pin every dependency to an exact version (`name==1.2.3`), runtime and development alike, so
  every machine and CI run gets the same code. To update one, change its version in
  `pyproject.toml`, run the checks, and say so in the PR. `ruff` and `ty` must also match the
  pre-commit hook. (Only direct dependencies are pinned; a lock file for the packages they pull in
  is a later step.) ✅

Setup:

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"   # Windows
.venv/bin/python -m pip install -e ".[dev]"       # macOS/Linux
```

## 2. Testing

- **Framework:** pytest, with pytest-cov for coverage. ✅
- **Location:** a `tests/` folder at the project root, next to the source folder — never inside
  the source folder. ✅
- **File naming:** `<module>_test.py`, matching the module under test
  (`recipe_ingest.py` → `tests/recipe_ingest_test.py`). Larger modules may split into
  `<module>_<area>_test.py`. ✅
- **Test naming:** `test_<behavior>` — describe what should happen, e.g.
  `test_instructions_header_is_not_a_new_recipe`. ✅
- **Test data:** small data files go in `tests/fixtures/` (recipe_project: `format_tests/`, three
  made-up recipes in `.docx`, `.pdf` and `.odt`). Shared fixtures go in `tests/conftest.py` once
  more than one test file needs them. ✅
- **Imports:** pytest's `pythonpath` setting makes source modules importable. No `sys.path`
  edits in test code. ✅
- **Isolation:** tests never read or write real user data. Anything a test writes goes into
  pytest's `tmp_path`. ✅
- **Regression tests:** every bug fix comes with a test that would have caught it. ✅
- **Coverage:** line coverage over the source folder (`src/astras_recipe_app/`), at least
  **80%**, enforced by `fail_under` in `pyproject.toml`. The floor may be raised, never lowered.
  Quote coverage as a whole percentage (89%). ✅
- **What to test:** important behavior directly, including valid imports, malformed input,
  duplicate imports and failed writes. ✅
- **Database tests** use a temporary SQLite database, never the real one. ✅
- **Reliable tests:** no network, no real clock, and no test depends on the order tests run in. ✅
  `pytest-randomly` (a dev tool) shuffles the tests on every run, including CI, and reseeds
  `random` for each test. It prints the seed; repeat a failing order with
  `pytest -p randomly --randomly-seed=<seed>`. Turn the shuffle off with `-p no:randomly`.

Run: `python -m pytest` from the project root (coverage report included).

## 3. Lint, format and types

| Check | Command | Rules / notes |
|---|---|---|
| Lint | `ruff check` | `E`, `F`, `W` (pycodestyle/pyflakes), `I` (import order), `B` (bugbear), `UP` (pyupgrade), `SIM` (simplify), `D101`/`D102`/`D103` (docstrings on public classes, methods and functions), `ANN` (type hints), `BLE001` (no blind `except Exception`); tests are exempt from the docstring and type rules |
| Format | `ruff format` | Line length 100. Use `ruff format --check` to check without changing files. |
| Types | `ty check` | Checks the hints; ruff's `ANN` rules require them. |

- Existing violations are a **baseline** to burn down, not a reason to skip the checks. When a
  commit touches a file, clean up that file's violations as part of the work. 🟡
- `ruff check --fix` handles the auto-fixable rules; review the diff before committing.

## 4. Pre-commit checks (trial)

The three checks above run automatically on staged Python files before each commit, via
[pre-commit](https://pre-commit.com/). Config: `.pre-commit-config.yaml` at the git repo root. 🟡

- **Turn on:** `pre-commit install` (once per clone).
- **Turn off:** `pre-commit uninstall`. The config file can stay; nothing else needs undoing.
- **Run by hand on everything:** `pre-commit run --all-files`.
- Keep the ruff/ty versions in `.pre-commit-config.yaml` in sync with the `dev` extra in `pyproject.toml`.
- This is a trial. If the overhead is too much, turn it off and run the checks by hand instead.

## 5. No local paths

- No absolute or user-specific paths in committed code or config — no `C:/Users/...`,
  `/home/...` or `C:/Program Files/...`. ✅
- Machine-specific values (data folders, external tool locations) come from **environment
  variables**. A committed `.env.example` lists every variable with a placeholder value; the real
  `.env` is gitignored. ✅
- Relative paths resolve from a fixed anchor (the config file's folder; a module's own location
  only for files that ship beside it, such as templates), not from whatever directory the command
  happens to run in. ✅
- The exception is the server files in `deploy/`: they may name the server's fixed locations
  (`/opt/family-recipes`, `/etc/family-recipes`, `/var/lib/family-recipes`), which are the same on
  any server and belong to no one person.

recipe_project: configuration lives in `config/`. `config/config.yaml` paths are relative to
`config/` or `${NAME}` variables, filled in by
`config_utils.load_config` from the environment or `recipe_project/.env`. The config file itself
is found by `config_utils.default_config_path()`: the file named by `ASTRAS_RECIPE_CONFIG`, else
`config/config.yaml` next to `src/`.

## 6. General

- Never commit secrets (API keys, passwords, `.env`).
- Generated and cache files are gitignored (`__pycache__/`, `.pytest_cache/`, `.ruff_cache/`,
  `.coverage`, `.venv/`).

## 7. Project layout

The layout below is in place. ✅ Files the project needs, such as data, docs, templates and
scripts, stay; nothing is deleted to fit the layout.

```
astras-recipe-app/
├── pyproject.toml           # package, dependencies and tool settings
├── README.md
├── docs/                    # standards, contributing guide, plan, log, PR descriptions
├── config/                  # checked-in runtime configuration the app reads
├── src/
│   └── astras_recipe_app/   # the package: one __init__.py, one module per job
│       ├── __init__.py
│       ├── recipe_ingest.py, ingredient_parsing.py, ...   # recipe processing and validation
│       ├── webapp_db.py     # SQLite queries and persistence
│       ├── config_utils.py  # loads and validates runtime settings
│       ├── recipe_schema.json                             # the schema it reads
│       └── templates/       # the web pages (Jinja2 HTML), one file per page
└── tests/
    ├── recipe_ingest_test.py
    └── webapp_db_test.py
```

- The app is named **astras-recipe-app**. That name, with hyphens, is the top folder and the
  `name` in `pyproject.toml`. Python package names can't contain hyphens (PEP 8 asks for
  lowercase with underscores), so the importable package is `astras_recipe_app`.
- Tests are named `<module>_test.py` (section 2). Only the package has an `__init__.py`.
- Run a script as a module, after `pip install -e ".[dev]"`:
  `python -m astras_recipe_app.recipe_ingest`.
- recipe_project today: the top folder is still `recipe_project`, because the project lives inside
  the website repository; it is renamed when the project gets its own repository. The package
  has about 20 modules, so more than the three in the sample layout. `config_utils.py` loads the
  settings and `webapp_db.py` holds the SQL; the recipe modules are named for what they do.
  🟡

## 8. Code organization

- Each module has one clear responsibility. 🟡
- Recipe validation and transformations work without SQLite or the UI. ✅
- SQL stays in the storage layer (`webapp_db.py` today), so callers work with recipes and menus
  without knowing the schema. ✅ (`webapp.py` gets its connection from `webapp_db` and does not
  import `sqlite3`.)

## 9. Configuration

- Tool settings (ruff, pytest, `ty`, coverage) are in `pyproject.toml`. ✅
- `config/` holds only files the app reads at run time, and safe example files
  (`config.example.yaml`). ✅
- Settings are loaded in one place (`config_utils.load_config`) and checked where they are used:
  each script asks for the folders and settings it needs. 🟡
- **No hard-coded places.** The folders and files the program reads or writes (logs, outputs,
  databases, caches) come from `paths` in the config, never from a string or a `__file__` lookup
  in the code. `tests/code_standards_test.py` checks this heuristically. ✅
- **Fixed names, written down.** These are assumed by name and documented in the README: where the
  config file is (`ASTRAS_RECIPE_CONFIG`, else the project's own `config/config.yaml`, in
  `config_utils` only), `.env` next to the `config/` folder, the reviewed data files
  `food_aliases.yaml`, `food_addendum.yaml` and `grocery_sections.yaml` beside `config.yaml`, and
  the files that ship beside a module (templates, the schema). A missing reviewed data file stops
  the command with a message; it is never skipped silently. ✅
- Settings and fixed tables that are not places (similarity thresholds, unit and keyword tables)
  are named constants at the top of a module, with a comment saying what they are. Move one into
  the config when someone needs to change it without editing code; tables a person edits (store
  sections, food aliases) already live in `config/`. ✅
- Secrets come from the environment (`.env`, gitignored), never from committed files. ✅
- A committed example (`config.example.yaml`, `.env.example`) lets a collaborator get started. ✅

## 10. Types and docstrings

- Every function in `src/` has type hints on its arguments and return value (a function that
  returns nothing needs no `-> None`). Ruff's `ANN` rules enforce this; tests are exempt, and
  `ANN401` is off because `Any` is used on purpose for JSON-shaped data and untyped libraries. ✅
- Public classes, methods and functions have a docstring; ruff enforces this (`D101`–`D103`). ✅
  "Public" means no leading underscore (section 13).
- A docstring says what the function does, its side effects, the exceptions a caller should
  handle, and conventions such as serving units or date formats where they matter.
- Signatures and docstrings change together.

## 11. Errors and logging

- Catch specific exceptions, where you can recover or explain what failed. A broad
  `except Exception` is allowed only where one file or recipe is isolated from the rest of a
  batch (a bad file must not stop a run). There it logs or records the item and the error, and
  carries a `# noqa: BLE001 - reason` comment. Ruff's `BLE001` refuses it anywhere else. ✅
- Use Python's `logging` module, not `print()`, for progress, warnings and errors. Configure the
  output once, at the executable entry point; use a module-level logger (`logging.getLogger(__name__)`)
  in every module. ✅
- Log a failure once, with enough context to diagnose it: the operation and the recipe ID or file. 🟡
- Use `print` only where the output is the command's interface. ✅

## 12. Data integrity

- Check imported data before writing it (`validate_recipe`, the JSON schema). ✅
- Use parameterized SQL, and transactions for changes that must succeed together. ✅
- Importing the same recipe twice has a defined result (`recipe_ingest` identity rules and
  `recipe_dedup`). ✅
- Changes to the SQLite schema use versioned migrations. ⏳

## 13. Naming and visibility

- A leading `_` marks a module-private name. Every other name is public: it has type hints and a
  docstring. ✅
- Modules and functions use `snake_case`, with no unclear abbreviations in public names. ✅
- **No real names or personal details** in code, comments, tests, docs or sample data: no
  contributors, users or recipe authors, and no personal blogs. Use User 1, User 2 and so on, or
  made-up names and `example.com`. The contributor on recipes comes from the local
  `config/config.yaml`. ✅

## 14. Branches, commits and pull requests

- Branch names start with `feat/`, `fix/` or `docs/`. ✅
- Stacked pull requests are merged in order, earliest first. ✅
- Each pull request has a description file in `docs/pull_requests/`. ✅
- Commits are focused (one topic each), and each commit passes the checks in section 16. 🟡
- Commit messages: a topic line, then bullets saying what changed and why. No double quotes.
- Plans and working notes go in `docs/tmp/` (gitignored). What is worth keeping goes in
  `docs/` (`Plan_Log.md`, `Project_Plan.md`, `pull_requests/`).

## 15. Continuous integration (CI)

GitHub Actions runs the checks on every pull request, again on each push to its branch, and on
pushes to `master`, only when `recipe_project/` changes. ✅

- It runs `pytest` (with the coverage floor), `ruff check`, `ruff format --check` and `ty check`
  on the whole project.
- It complements pre-commit (section 4): pre-commit is quick, runs on staged files and can be
  skipped; CI covers the whole project, runs `pytest` and can't be skipped.
- It checks the final commit of a push, not every commit.
- Its actions are pinned to a commit hash (with the version in a comment), not a version label that
  the action's owner can move. To update one, look up the new release's commit and replace both.
- The workflow is `.github/workflows/recipe_project.yml` at the repository root. It runs on
  Python 3.14 on Linux, in a fresh virtual environment built from `pyproject.toml`, so it
  also shows a missing dependency or a test that needs a file that isn't committed.
- All four checks run even if one fails, so one run shows everything that is wrong.

## 16. Before a pull request

Every pull request meets all of these. The PR description doesn't repeat the list; it ends with
a short statement that all code standards hold, with the test count and coverage (a whole
percentage).

- `ruff check` and `ruff format --check` pass.
- `ty check` passes.
- `pytest` passes with coverage at or above the `fail_under` floor.
- Public names have docstrings (ruff checks this), and there are no real names (section 13).
- `git diff --check` passes (no whitespace errors).
- No real user data (recipe collection files, USDA data files), credentials or `.env` included.
- No local paths in committed code or config (section 5), and no hard-coded places or names in
  the code (section 9).
- The pull request has a description file in `docs/pull_requests/` (section 14).
- The project's progress log and plan are updated (recipe_project: `docs/Plan_Log.md` and
  `docs/Project_Plan.md`).
