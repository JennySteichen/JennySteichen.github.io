# Code Standards

Standards for Python projects. They live here in `recipe_project` for now; they are written so
they can be copied to other projects later. Tool settings live in the project's `pyproject.toml`.

**Status key:** ✅ in place · 🟡 in place with a baseline still to burn down · ⏳ not yet adopted

---

## 1. Environment

- One virtual environment per project, at the project root: `<project>/.venv/` (gitignored). ✅
- Runtime dependencies in `requirements.txt`; development tools in `requirements-dev.txt`, which
  includes the runtime file with `-r`. ✅
- Pin versions of tools that must match across machines and hooks (currently `ruff`, `ty`). ✅

Setup:

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt   # Windows
.venv/bin/python -m pip install -r requirements-dev.txt       # macOS/Linux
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
- **Shared fixtures** go in `tests/conftest.py`; small test data files in `tests/fixtures/`. ⏳
  (recipe_project's fixtures still live in `input_files/FormatTests/`.)
- **Imports:** pytest's `pythonpath` setting makes source modules importable. No `sys.path`
  edits in test code. ✅
- **Isolation:** tests never read or write real user data. Anything a test writes goes into
  pytest's `tmp_path`. ✅
- **Regression tests:** every bug fix comes with a test that would have caught it. ✅
- **Coverage:** at least **80% overall**, enforced by `fail_under` in `pyproject.toml`. The floor
  may be raised, never lowered. ✅

Run: `python -m pytest` from the project root (coverage report included).

## 3. Lint, format and types

| Check | Command | Rules / notes |
|---|---|---|
| Lint | `ruff check` | `E`, `F`, `W` (pycodestyle/pyflakes), `I` (import order), `B` (bugbear), `UP` (pyupgrade), `SIM` (simplify) |
| Format | `ruff format` | Line length 100. Use `ruff format --check` to check without changing files. |
| Types | `ty check` | New or changed functions get type hints. |

- Existing violations are a **baseline** to burn down, not a reason to skip the checks. When a
  commit touches a file, clean up that file's violations as part of the work. 🟡
- `ruff check --fix` handles the auto-fixable rules; review the diff before committing.

## 4. Pre-commit checks (trial)

The three checks above run automatically on staged Python files before each commit, via
[pre-commit](https://pre-commit.com/). Config: `.pre-commit-config.yaml` at the git repo root. 🟡

- **Turn on:** `pre-commit install` (once per clone).
- **Turn off:** `pre-commit uninstall`. The config file can stay; nothing else needs undoing.
- **Run by hand on everything:** `pre-commit run --all-files`.
- Keep the ruff/ty versions in `.pre-commit-config.yaml` in sync with `requirements-dev.txt`.
- This is a trial. If the overhead is too much, turn it off and run the checks by hand instead.

## 5. No local paths

- No absolute or user-specific paths in committed code or config — no `C:/Users/...`,
  `/home/...` or `C:/Program Files/...`. ✅
- Machine-specific values (data folders, external tool locations) come from **environment
  variables**. A committed `.env.example` lists every variable with a placeholder value; the real
  `.env` is gitignored. ✅
- Relative paths resolve from a fixed anchor (the config file's folder, or `Path(__file__)` in
  code), not from whatever directory the command happens to run in. ✅

recipe_project: configuration lives in `config/`. `config/config.yaml` paths are relative to
`config/` or `${NAME}` variables, filled in by
`config_utils.load_config` from the environment or `recipe_project/.env`.

## 6. General

- Never commit secrets (API keys, passwords, `.env`).
- Use Python's standard `logging` module instead of `print()` for runtime
  progress, warnings, and errors. Configure console and ignored local-file
  output at executable entry points; use module-level loggers in libraries.
- Generated and cache files are gitignored (`__pycache__/`, `.pytest_cache/`, `.ruff_cache/`,
  `.coverage`, `.venv/`).
- Commit messages: a topic line, then bullets saying what changed and why. No double quotes.

## 7. Before a pull request

Every pull request meets all of these. The PR description doesn't repeat the list; it ends with
a short statement that all code standards hold, with the test count and coverage.

- `ruff check` and `ruff format --check` pass.
- `ty check` passes.
- `pytest` passes with coverage at or above the `fail_under` floor.
- `git diff --check` passes (no whitespace errors).
- No real user data (recipe collection files, USDA data files), credentials or `.env` included.
- No local paths in committed code or config (section 5).
- The project's progress log and plan are updated (recipe_project: `docs/Plan_Log.md` and
  `code/Project_Plan.md`).
