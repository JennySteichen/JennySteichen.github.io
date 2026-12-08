"""
Tests for recipe text splitting and servings parsing in recipe_ingest.py.

Run from recipe_project/:  python -m pytest
"""

import json
from pathlib import Path

import pytest

from recipe_ingest import parse_servings, split_into_recipes, parse_recipe_block, process_recipe_dir
from schema_validator import validate_recipe

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "input_files" / "FormatTests"


# -------------------------
# parse_servings
# -------------------------


@pytest.mark.parametrize(
    "line, expected",
    [
        ("Serves 4", 4),
        ("Servings: 6", 6),
        ("SERVES 2", 2),
        ("Makes 8 servings", 8),
        ("Yield: 4 servings", 4),
        ("4 servings", 4),
        ("Makes about 6 portions", 6),
        ("Serves 4-6", 4),  # range -> lower number (conservative)
        ("Serves 4 to 6", 4),
    ],
)
def test_parse_servings_recognized(line, expected):
    assert parse_servings(line) == expected


@pytest.mark.parametrize(
    "line",
    [
        "Makes 12 cookies",  # ambiguous: cookies aren't necessarily servings
        "Serving suggestion: rice",
        "Serving size: 1 cup",
        "Servings 0",
        "Instructions",
        "1 cup lentils",
    ],
)
def test_parse_servings_not_a_servings_line(line):
    assert parse_servings(line) is None


# -------------------------
# split_into_recipes
# -------------------------


def test_instructions_header_is_not_a_new_recipe():
    # Regression: "Instructions" used to be taken as a new recipe title,
    # cutting off the real recipe's instructions (Plan_Log 2026-08-22).
    lines = ["Test Soup", "Ingredients", "1 cup lentils", "Instructions", "Boil it."]
    assert split_into_recipes(lines) == [lines]


def test_title_case_ingredient_does_not_split():
    lines = [
        "Test Soup",
        "Ingredients",
        "Salt And Pepper",
        "1 cup lentils",
        "Instructions",
        "Boil it.",
    ]
    assert split_into_recipes(lines) == [lines]


def test_one_word_instruction_does_not_split():
    lines = ["Roast Veg", "Ingredients", "2 carrots", "Directions", "Roast"]
    assert split_into_recipes(lines) == [lines]


def test_servings_line_is_not_a_title():
    lines = ["Test Soup", "Ingredients", "x", "Instructions", "Boil it.", "Serves 4"]
    assert split_into_recipes(lines) == [lines]


def test_two_recipes_in_one_file_are_split():
    first = ["Recipe One", "Ingredients", "1 cup oats", "Instructions", "Mix well."]
    second = ["Recipe Two", "Ingredients", "2 carrots", "Method", "Roast them."]
    assert split_into_recipes(first + second) == [first, second]


# -------------------------
# parse_recipe_block
# -------------------------


def _parse(block):
    return parse_recipe_block(
        block, "Soups", Path("soup.txt"), "/abs/soup.txt", nutrition_index=None
    )


def test_servings_parsed_and_not_treated_as_content():
    recipe = _parse(
        ["Test Soup", "Serves 4", "Ingredients", "1 cup lentils", "Instructions", "Boil it."]
    )
    assert recipe["servings"] == 4
    assert len(recipe["ingredients"]) == 1
    assert recipe["instructions"] == ["Boil it."]


def test_servings_none_when_absent():
    recipe = _parse(["Test Soup", "Ingredients", "1 cup lentils", "Instructions", "Boil it."])
    assert recipe["servings"] is None


# -------------------------
# End to end on committed fixtures
# -------------------------


def test_ingest_format_fixtures(tmp_path):
    process_recipe_dir(FIXTURE_DIR, tmp_path, nutrition_index=None)

    recipes = [json.loads(p.read_text(encoding="utf-8")) for p in tmp_path.rglob("*.json")]
    titles = sorted(r["title"] for r in recipes)

    # .docx and .pdf of Lentil Soup collapse to one recipe; no spurious
    # "Instructions" pseudo-recipe.
    assert titles == ["Test Lentil Soup", "Test Roasted Carrots"]
    for r in recipes:
        assert r["ingredients"], r["title"]
        assert r["instructions"], r["title"]
        assert validate_recipe(r) == []
