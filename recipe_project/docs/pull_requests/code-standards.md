# Draft pull request: Code standards

Base branch: `fix/pr-feedback` (this PR is stacked on the review-fixes PR; merge the earlier PRs
first).

This PR tightens the project's standards and checks them with the tools. The contributor name is
no longer written into the code, public names must have docstrings, and the standards cover how
the code is laid out and how the project is worked on.

## What changed

| Area | What | Commits |
|---|---|---|
| Contributor | `contributor` is a required setting in `config/config.yaml`, not a name written in the code. If it is missing, ingest asks for a name; with nobody to ask, it stops with an error. The user's name in comments and tests is replaced by a made-up one | a7befce |
| Docstrings | Ruff checks that public classes, methods and functions have a docstring (tests are exempt). The 43 missing docstrings are written in 13 modules | d261311 |
| Standards | `CODE_STANDARDS.md` gets the target project layout, code organization, configuration, types and docstrings, errors and logging, data integrity, naming and visibility, branches and PRs, and CI. Coverage is defined as line coverage and quoted as a whole percentage | 81d2a4a |
| Layout | `code/` becomes `src/astras_recipe_app/`, with one `__init__.py`; templates and the schema stay beside the modules; the README moves to the project root. Dependencies move from the two requirements files into `pyproject.toml`. Imports, the few lookups of the project folder, the pytest, coverage, ruff and `ty` paths, pre-commit, CI and the docs follow. No function changes | (next commit) |
| Contributing | New `CONTRIBUTING.md`: setup, the working loop, the PR description and review. It links to the standards instead of repeating them | e7181ab |
| CI | A GitHub Actions workflow runs pytest with the coverage floor, ruff check, ruff format --check and ty check on pull requests that change `recipe_project/` (Python 3.14, Linux) | (this commit) |
| Real names | Names of a recipe author, a blog and a meal-plan author are replaced by made-up names in a code comment, two tests and the Plan_Log; a real blog address in a test becomes `example.com`. Nothing else in the tests changes | (this commit) |
| Docs | Plan_Log entry; the docstring and code-organization to-dos are closed; this description | (this commit) |

## Changes for existing setups

- **Add `contributor` to your `config/config.yaml`.** Without it, ingest asks for a name each time
  it runs, and stops with an error when it is run without a terminal. The example file has a
  `User 1` placeholder to replace.
- Recipes already ingested and unchanged keep their old contributor until the collection is
  rebuilt.
- **Public names now need a docstring.** Ruff, the pre-commit hook and the checks before a PR fail
  without one. Names that start with an underscore are exempt.
- **The code moved.** Modules are now in `src/astras_recipe_app/`, so run `pip install -e ".[dev]"`
  once in your environment (the requirements files are gone), and run scripts as modules, for
  example `python -m astras_recipe_app.recipe_ingest` and
  `python -m uvicorn astras_recipe_app.webapp:app`. The README has each command.
- The top folder is still `recipe_project`; the rename waits for the project's own repository.

## How it was checked

- The two new contributor paths (configured, and asked for) are covered by tests, including a
  blank answer, no terminal and closed input.
- The tests were run on a copy that held only the files git includes (no USDA data, `.env` or
  `config.yaml`): all passed. The workflow's first real run is on this PR.
- The 43 docstrings add no code. I checked the ones that describe behavior against the code.

## Decisions

- **Both `CODE_STANDARDS.md` and `CONTRIBUTING.md`.** The standards are written to be copied to
  other projects; `CONTRIBUTING.md` is about this one.
- **Names.** The project is `astras-recipe-app` (with hyphens); the importable package is
  `astras_recipe_app` (with underscores). Tests stay named `<module>_test.py`.
- **Coverage** is quoted as a whole percentage (89%), not to two decimals.

## Code standards

All checks in [`docs/CODE_STANDARDS.md`](../CODE_STANDARDS.md) hold: 595 tests pass with 89%
coverage (80% floor), and ruff, `ty` and `git diff --check` are clean.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
