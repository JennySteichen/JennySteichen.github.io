# Draft pull request: Code standards

Base branch: `fix/pr-feedback` (this PR is stacked on the review-fixes PR; merge the earlier PRs
first).

This PR brings the project up to the code standards and writes the standards down. The contributor
name is no longer written into the code, the code moves into the standard `src/` package layout,
every function has type hints and every public name a docstring (both checked by ruff), and the
standards cover how the code is laid out and how the project is worked on. Apart from the few cases
listed under "Behavior that changes", no function behaves differently.

## What changed

| Area | What | Commits |
|---|---|---|
| Contributor | `contributor` is a required setting in `config/config.yaml`, not a name written in the code. If it is missing, the command asks for a name; with nobody to ask, it stops with an error. `recipe_ingest` uses it, and so does `recipe_dedup` when it writes a consolidated collection | a7befce, 453d1b3 |
| Real names | Names of a recipe author, a blog, a chocolatier and a meal-plan author are replaced by made-up names in a code comment, two tests and the Plan_Log; a real blog address in a test becomes `example.com`. Nothing else in the tests changes | db97df5 |
| Docstrings | Ruff checks that public classes, methods and functions have a docstring (tests are exempt). The 43 missing docstrings are written in 14 modules | d261311 |
| Standards | `CODE_STANDARDS.md` gets the target project layout, code organization, configuration, types and docstrings, errors and logging, data integrity, naming and visibility, branches and PRs, and CI. Coverage is defined as line coverage and quoted as a whole percentage | 81d2a4a |
| Contributing | New `CONTRIBUTING.md` (setup, the working loop, the PR description and review) that links to the standards instead of repeating them; moved into `docs/` next to them | e7181ab, f62a344 |
| Docs | Plan_Log entry, to-do lists, and the first version of this description | 6aa3e8f |
| CI | A GitHub Actions workflow runs pytest with the coverage floor, ruff check, ruff format --check and ty check on pull requests that change `recipe_project/` (Python 3.14, Linux) | f563199 |
| Assistant files | `CLAUDE.md` is no longer tracked; `CLAUDE.local.md` and `.claude/` are ignored | 87296b9, eb9e900 |
| Layout | `code/` becomes `src/astras_recipe_app/`, with one `__init__.py`; templates and the schema stay beside the modules; the README moves to the project root. Dependencies move from the two requirements files into `pyproject.toml`. Imports, the lookups of the project folder, the pytest, coverage, ruff and `ty` paths, pre-commit, CI and the docs follow | 47820c3, 853dd51 |
| Test data | The three made-up format test recipes move from `input_files/FormatTests/` to `tests/fixtures/format_tests/`; `input_files/` and three unused ignore lines go | eb9e900 |
| SQL | The one SQL query outside the storage module moves into it (`count_recipes`), and `webapp.py` no longer imports `sqlite3` | d1a2102 |
| Exceptions | The `.docx` fallback catches only the errors a damaged file raises. Ruff's `BLE001` now allows a broad `except Exception` only where one file or recipe is isolated from a batch, with a reason beside it | 4d89a0f |
| Test order | `pytest-randomly` shuffles the tests on every run. Ten random orders and each test file on its own pass | ee7cfab |
| Type hints | All functions in `src/` (about 275 hints in nine modules) are typed, and ruff's `ANN` rules require it from now on | e387316, b7389b9, cd8d25d, 2f8fae1, 42e41b7 |
| Python version | `requires-python` and ruff's target move from 3.12 to 3.14, the only version run locally and in CI | e1fd3ec |
| Pinned versions | Every dependency in `pyproject.toml` is pinned to an exact version, `httpx2` has a comment, and the CI actions are pinned to commit hashes | fb7d7dc |
| Config | The log file, menu documents, nutrition review, HTML pages and database are `paths` settings in `config.yaml` instead of folders written in the code; where the config file itself is gets one definition (`ASTRAS_RECIPE_CONFIG`, else the project's own). A test fails if a location is written in code again | 8c46e88 |
| Review fixes | A missing reviewed data file stops the command instead of being skipped; one name for the config path; one rule for the nutrition settings in every command (a USDA folder needs a cache setting) | 3a04585, 4f1c429 |
| Docs | README gets an "Ingest recipes" section and a note on where `config.yaml` is found; two docstrings corrected | c8bfc72 |

## Reviewing

The diff is large because the code moves, so it reads best commit by commit. `47820c3` holds the
move and the imports, paths and tooling that follow from it; git shows each module as a rename,
and `git diff -M` hides the unchanged lines. Every other commit has one topic and was checked
before it was committed.

## Changes for existing setups

- **The code moved.** Modules are now in `src/astras_recipe_app/`. Run `pip install -e ".[dev]"`
  once in your environment (the two requirements files are gone), and run scripts as modules, for
  example `python -m astras_recipe_app.recipe_ingest` and
  `python -m uvicorn astras_recipe_app.webapp:app`. The README has each command. The top folder is
  still `recipe_project`; the rename waits for the project's own repository.
- **Python 3.14 or newer is required** (`requires-python` and ruff's target were 3.12, but only
  3.14 was ever run). Ruff's 3.14 target removes quotes from two annotations and writes
  `except TypeError, ValueError:` without parentheses in two places (PEP 758); nothing else changes.
- **Add `contributor` to your `config/config.yaml`.** Without it, ingest (and `recipe_dedup` when
  you pass `--consolidated_dir`) asks for a name each time it runs, and stops with an error when it
  is run without a terminal. The example file has a
  `User 1` placeholder to replace. Recipes already ingested and unchanged keep their old
  contributor until the collection is rebuilt.
- **Tests run in a random order.** Each run prints its seed; repeat an order with
  `pytest -p randomly --randomly-seed=<seed>`, or turn the shuffle off with `-p no:randomly`.
- **Keep `food_aliases.yaml`, `food_addendum.yaml` and `grocery_sections.yaml` beside your
  `config.yaml`**, under those names (an install with the config elsewhere must copy them there).
  A command that needs one now stops with a message naming it; before, a missing alias or addendum
  file was skipped silently. `.env` is read from the folder that holds the `config/` folder.
- **Add the new `paths` settings to your `config/config.yaml`:** `log_file` (optional; without it
  only the console is used), `meal_plan_dir`, `nutrition_review_file` and `html_dir`, each relative
  to the `config/` folder. Copy them from `config/config.example.yaml`; a command that needs one
  that is missing stops with a message naming it. A regular (non-editable) install now works if
  `ASTRAS_RECIPE_CONFIG` names your `config.yaml`.
- **Dependencies are pinned** to exact versions. To update one, change its version in
  `pyproject.toml`, run the checks, and say so in the PR.
- **New code must pass more checks.** Ruff now requires docstrings on public names, type hints on
  every function in `src/`, and a reason beside any broad `except Exception`.
- `CLAUDE.md` is no longer in the repository. Anyone who wants it keeps the same text in the
  ignored `CLAUDE.local.md`.
- The folders `html_files/`, `json_files/` and `pdf_files/` are not used by the program; anyone with
  leftovers there can delete them.

## Behavior that changes

Everything else is moves, hints and docstrings. These few places behave differently:

- **Consolidated recipes now carry the contributor.** The name used to be fixed in the parser, so
  every recipe the deduplication step wrote had it. With the name moved to the config, a
  consolidated collection would have had none; `recipe_dedup --consolidated_dir` now asks for or
  reads the configured name and writes it on each record. A report-only run needs no name.
- **One rule for the nutrition settings.** If `paths.nutritional_db_dir` is set,
  `paths.nutrition_index_cache` must be set too; every command (`recipe_ingest`, `recipe_dedup`,
  `nutrition_review`) stops with a message naming it otherwise. Before, `recipe_ingest` crashed and
  `recipe_dedup` quietly skipped nutrition while logging a misleading "no FDC data". With neither
  setting, nutrition is skipped with a warning. All three commands share one function.
- **A missing reviewed data file is an error** (see above), where aliases and addendum foods used
  to be dropped without a word.
- **Consolidating needs a contributor.** `recipe_dedup.run` and `consolidate` refuse to write
  recipes without one (the command asks for it), so no recipe is written with none.
- **No USDA folder and no cache.** `load_or_build_index` used to fail with an unclear `TypeError`
  when it had to build the nutrition cache but no USDA folder was configured. It now raises a
  `ValueError` that says to set `paths.nutritional_db_dir`. A test covers it.
- **Damaged `.docx` files.** The fallback to LibreOffice now covers exactly the errors a damaged
  or mislabeled file raised in tests (not a Word file, a zip without the Word parts, broken XML).
  Any other error in the reader now stops that file with its message instead of being retried.
  None of the 45 `.docx` files in the real collection takes this path.
- **An impossible label.** `_field_for` raises a `ValueError` instead of returning `None` for a
  nutrient label that matches no field. The code already says this cannot happen.

## How it was checked

- **Tests:** 622 pass, with 90% coverage (80% floor). New tests cover the contributor paths (ingest
  and consolidated output), the
  three damaged-file cases and an unexpected reader error, a run that continues past an unreadable
  file, the record count, and the missing-folder error.
- **Test order:** ten random orders, each test file on its own, and reversed file order all pass.
- **Clean environment:** the four checks pass in a fresh virtual environment built from
  `pyproject.toml`, on a copy that held only the files git includes (no USDA data, `.env` or
  `config.yaml`). Each script starts with `python -m astras_recipe_app.<module> --help`.
- **Real collection, read-only:** every `.docx` in the real recipe folder read cleanly (45 of 45)
  before and after the type changes. A scan of the `.odt` and `.pdf` files also found 15 that are
  skipped as unreadable (9 `.odt`, 6 `.pdf`); they are listed in the roadmap and not changed here.
- **The workflow itself** runs for the first time on this PR.

## Decisions

- **Both `CODE_STANDARDS.md` and `CONTRIBUTING.md`, both in `docs/`.** The standards are written to
  be copied to other projects; `CONTRIBUTING.md` is about this one.
- **Names.** The project is `astras-recipe-app` (with hyphens); the importable package is
  `astras_recipe_app` (with underscores). Tests stay named `<module>_test.py`. Module names are
  unchanged, and the top folder is renamed when the project gets its own repository.
- **Dependencies live in `pyproject.toml`** only, so there is one list to keep, and all of them
  are pinned to exact versions (the packages they pull in are not; a lock file is a later step).
  The CI actions are pinned to commit hashes.
- **The minimum Python is the tested one (3.14)**, set in `requires-python`, ruff's `target-version`
  and CI together, instead of claiming 3.12 without testing it.
- **Broad catches stay at three batch boundaries** (one file, one recipe), enforced by a lint rule
  instead of narrowed to lists that the next unusual file would outgrow.
- **Where things are is configured, not coded.** One value stays in the code, where `config.yaml`
  is, and an environment variable can change it. Thresholds and fixed lookup tables stay as named
  constants in the modules; only places and names are moved.
- **Coverage** is quoted as a whole percentage, not to two decimals.

## Code standards

All checks in [`docs/CODE_STANDARDS.md`](../CODE_STANDARDS.md) hold: 622 tests pass with 90%
coverage (80% floor), and ruff, `ty` and `git diff --check` are clean.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
