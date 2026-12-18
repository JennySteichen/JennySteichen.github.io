"""Checks of the code standards that ruff cannot make (see docs/CODE_STANDARDS.md).

These are heuristics: they catch the common ways a location gets written in code, and review
catches the rest.
"""

import re
from pathlib import Path

SOURCE_DIR = Path(__file__).resolve().parents[1] / "src" / "astras_recipe_app"

# Modules that may find a file from their own location, and why.
LOCATES_ITSELF = {
    "config_utils.py": "the one place that says where config.yaml is",
    "render_recipe_html.py": "its HTML template sits beside it",
    "schema_validator.py": "recipe_schema.json sits beside it",
    "signin_prototype.py": "its HTML template sits beside it",
    "webapp.py": "its HTML templates sit beside it",
}

# Folders and files the program writes to, which must come from `paths` in config.yaml.
WRITTEN_LOCATION = re.compile(
    r"""["'](data|html_files|logs|meal_plans|nutrition_index\.json)["'/]"""
)


def test_only_the_listed_modules_find_files_from_their_own_location():
    found = {
        path.name
        for path in SOURCE_DIR.glob("*.py")
        if "__file__" in path.read_text(encoding="utf-8")
    }

    assert found == set(LOCATES_ITSELF), (
        "A module finds a folder from its own location. Take the folder from `paths` in "
        "config.yaml instead (require_path), or list the module in LOCATES_ITSELF with a reason."
    )


def test_no_folder_the_program_writes_to_is_written_in_the_code():
    offenders = []
    for path in sorted(SOURCE_DIR.glob("*.py")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            code = line.split("#", 1)[0]
            if WRITTEN_LOCATION.search(code) and not code.lstrip().startswith(('"', "'")):
                offenders.append(f"{path.name}:{number}: {line.strip()}")

    assert not offenders, "Hard-coded locations (use `paths` in config.yaml):\n" + "\n".join(
        offenders
    )
