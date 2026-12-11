# recipe_project

Follow the code standards in [docs/CODE_STANDARDS.md](docs/CODE_STANDARDS.md): pytest tests in
`tests/` named `<module>_test.py`, ruff check / ruff format / ty clean on any file you change,
coverage never below the `fail_under` floor in `pyproject.toml`, and no local paths in committed
code or config.

- Use the project venv: `.venv/Scripts/python -m pytest` (and `-m ruff`, `-m ty`) from `recipe_project/`.
- Progress and decisions are logged in `docs/Plan_Log.md`; the roadmap is `code/Project_Plan.md`.
