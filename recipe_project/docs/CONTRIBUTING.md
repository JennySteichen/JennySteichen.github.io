# Contributing to the recipe project

How to work on this project day to day. The rules for the code, for commits and pull requests, and
the checks that prove them are in [CODE_STANDARDS.md](CODE_STANDARDS.md); this page
links to them and doesn't repeat them. (The `CONTRIBUTING.md` at the repository root is for the
website.)

## Set up

Run from `recipe_project/`:

1. Create the environment (Python 3.14 or newer) and install the tools:
   - `python -m venv .venv`
   - `.venv/Scripts/python -m pip install -e ".[dev]"` (macOS/Linux: `.venv/bin/python`). This
     installs the project itself and its development tools.
2. Copy `config/config.example.yaml` to `config/config.yaml`, and set `contributor` to your name.
3. Copy `.env.example` to `.env` and set the folders and tool locations it lists.
   `config/config.yaml` and `.env` stay on your machine; never commit them.
   The code finds `config.yaml` from its own location (an editable install). For any other install,
   set `ASTRAS_RECIPE_CONFIG` to the path of your `config.yaml`.
4. Optional: `pre-commit install` (once per clone) to run ruff and `ty` on staged files before each
   commit.

More detail is in [README.md](../README.md). To update a dependency, change its exact version in
`pyproject.toml` (see the standards, section 1) and run the checks.

## The loop

1. **Branch** from the right base (naming rules: standards section 14). For a follow-up to a pull
   request that isn't merged yet, branch from that PR's branch, say so in the new PR, and merge
   stacked PRs in order.
2. **Change** one topic at a time. A bug fix comes with a test that would have caught it.
3. **Check** from `recipe_project/`, with the checks from standards section 16:
   - `.venv/Scripts/python -m pytest`
   - `.venv/Scripts/python -m ruff check`
   - `.venv/Scripts/python -m ruff format --check`
   - `.venv/Scripts/python -m ty check`
   - `git diff --check`
4. **Commit** one topic at a time, each commit passing the checks. Stage files by name
   (`git add <files>`), not `git add .`, so nothing local goes in by accident.
5. **Open a pull request** with a description file in `docs/pull_requests/` (below).

## The pull request description

`docs/pull_requests/<NN>-<topic>.md`, where `<NN>` is the pull request number in two digits
(`06-user-features.md`), holds:

- what changed, as a table of areas and commits;
- anything that changes existing setups, such as a rebuild or a renamed setting;
- how it was checked, and for a review-feedback PR the resolution of each comment;
- the closing statement from standards section 16.

Update `docs/Plan_Log.md` (what was done and decided) and `docs/Project_Plan.md` (the roadmap) when
the work changes them. Anything a review postpones goes into the roadmap so it isn't lost.

## Review

A reviewer looks at:

- whether each change does what the description says, and whether anything could give wrong results
  for existing recipes or setups;
- tests for the new behavior, including bad input;
- whether the standards hold.

## Where things are

- [CODE_STANDARDS.md](CODE_STANDARDS.md): the rules and the checks.
- [Project_Plan.md](Project_Plan.md): the roadmap.
- [Plan_Log.md](Plan_Log.md): progress and decisions, newest first.
