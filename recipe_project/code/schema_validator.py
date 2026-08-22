import json
from pathlib import Path

from jsonschema import Draft202012Validator

SCHEMA_PATH = Path(__file__).parent / "recipe_schema.json"

with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
    _RECIPE_SCHEMA = json.load(f)

_recipe_validator = Draft202012Validator(_RECIPE_SCHEMA)


def validate_recipe(recipe: dict) -> list[str]:
    """
    Validate a recipe dict against recipe_schema.json.
    Returns a list of human-readable error messages (empty if valid).
    """
    errors = sorted(_recipe_validator.iter_errors(recipe), key=lambda e: list(e.path))
    return [
        f"{'/'.join(str(p) for p in error.path) or '<root>'}: {error.message}"
        for error in errors
    ]
