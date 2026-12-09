"""
Tests for recipe text splitting and servings parsing in recipe_ingest.py.

Run from recipe_project/:  python -m pytest
"""

import json
from pathlib import Path

import pytest
from odf.opendocument import OpenDocumentText
from odf.text import H, P

from recipe_ingest import (
    clean_lines,
    clean_title,
    parse_recipe_block,
    parse_servings,
    process_recipe_dir,
    read_odt,
    split_into_recipes,
)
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


def test_labeled_title_always_starts_a_recipe():
    # Regression: recipe-program exports ("Title: X / Category: Y / ---") lost
    # titles that weren't fully Title Case -- the "Title:" line was swallowed
    # by the previous recipe and "Category: Entree" became the title.
    first = ["Title: Almond Milk", "Category: Breakfast", "---", "Ingredients", "1 c almonds"]
    second = ["Title: Chana masala", "Category: Entree", "---", "Ingredients", "1 c chickpeas"]
    third = ["RECIPE: Mush", "Ingredients", "Cream of Buckwheat"]
    assert split_into_recipes(first + second + third) == [first, second, third]


def test_preparation_label_after_separator_does_not_split():
    # Regression (recipes.txt exports): "---" after the Instructions header
    # counted as an instruction, so "Early Preparation:" became a new recipe.
    lines = [
        "Title: Kitchiri",
        "---",
        "Ingredients",
        "---",
        "1 cup lentils",
        "---",
        "Instructions",
        "---",
        "Early Preparation:",
        "1. Soak the lentils.",
        "Main Preparation:",
        "2. Cook the rice.",
    ]
    assert split_into_recipes(lines) == [lines]


def test_preamble_before_labeled_title_joins_that_recipe():
    # Regression (Gingerbreadmen.odt): "SOURCE: ..." above "RECIPE: ..." was
    # emitted as a one-line recipe of its own.
    lines = ["SOURCE: adapted from Gluten-free Gourmet", "RECIPE: Gingerbread", "INGREDIENTS:", "x"]
    assert split_into_recipes(lines) == [
        ["RECIPE: Gingerbread", "SOURCE: adapted from Gluten-free Gourmet", "INGREDIENTS:", "x"]
    ]


@pytest.mark.parametrize(
    "line", ["---", "Category: Entree", "Cuisine: Raw, Gluten-Free", "Page 6", "Before Dinner:"]
)
def test_separator_and_metadata_lines_are_not_titles(line):
    # Regression: "---".title() == "---", so separators started fake recipes.
    lines = ["Test Soup", "Ingredients", "1 cup lentils", "Instructions", "Boil it.", line]
    assert split_into_recipes(lines) == [lines]


@pytest.mark.parametrize(
    "line, expected",
    [
        ("Title: Almond Milk", "Almond Milk"),
        ("RECIPE: Mush", "Mush"),
        ("recipe:Holiday Rice", "Holiday Rice"),
        ("Tomato Recipe", "Tomato Recipe"),
        ("Sprouted Mung Lentils2006-03-28T00:00:00Source: Sulaksnha Devi", "Sprouted Mung Lentils"),
        ("Kitchiri2006-04-09T00:00:00Based on recipe in a book", "Kitchiri"),
        ("Almond Milk", "Almond Milk"),
    ],
)
def test_clean_title_removes_label(line, expected):
    assert clean_title(line) == expected


def test_clean_lines_drops_byte_order_mark():
    assert clean_lines("﻿Kitchiri\nIngredients\n") == ["Kitchiri", "Ingredients"]


# -------------------------
# read_odt
# -------------------------


def test_read_odt_keeps_heading_title_in_order(tmp_path):
    # Regression: only paragraphs were read, so a title styled as a heading was
    # lost and the description line became the title.
    doc = OpenDocumentText()
    doc.text.addElement(H(outlinelevel=1, text="Almond Milk"))
    doc.text.addElement(P(text="A frothy beverage that goes great with warm cereal."))
    doc.text.addElement(P(text="INGREDIENTS:"))
    doc.text.addElement(P(text="1 c whole almonds"))
    path = tmp_path / "AlmondMilk.odt"
    doc.save(str(path))

    assert clean_lines(read_odt(path)) == [
        "Almond Milk",
        "A frothy beverage that goes great with warm cereal.",
        "INGREDIENTS:",
        "1 c whole almonds",
    ]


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


def test_title_label_not_stored_in_title():
    recipe = _parse(["Title: Almond Milk", "Ingredients", "1 c almonds", "Instructions", "Blend."])
    assert recipe["title"] == "Almond Milk"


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
