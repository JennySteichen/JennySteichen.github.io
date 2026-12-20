"""Tests for merging two recipes side by side (recipe_merge.py)."""

from typing import Any

import pytest

from astras_recipe_app.ingredient_parsing import parse_ingredient_line
from astras_recipe_app.recipe_edit import apply_edit, parse_form
from astras_recipe_app.recipe_ingest import compute_content_hash
from astras_recipe_app.recipe_merge import (
    field_rows,
    ingredient_rows,
    merged_form,
    picks_from,
    with_sources,
)
from astras_recipe_app.schema_validator import validate_recipe


def recipe(title: str, lines: list[str], file_name: str = "a.txt", **extra: Any) -> dict[str, Any]:
    made = {
        "id": f"id-{title}",
        "title": title,
        "author": None,
        "contributor": "User 1",
        "meal_type": "Breakfasts",
        "source": {"file_path": file_name, "file_type": "txt"},
        "servings": None,
        "time": {"prep_minutes": None, "cook_minutes": None},
        "ingredients": [parse_ingredient_line(line) for line in lines],
        "instructions": ["Mix.", "Cook."],
        "tags": [],
        "nutrition": None,
        **extra,
    }
    made["content_hash"] = compute_content_hash(made)
    assert validate_recipe(made) == []
    return made


CREPES = recipe("Dosa Crepes", ["1 cup rice flour", "1 cup urad dal", "salt to taste", "oil"])
WRAPS = recipe(
    "Dosa Wraps",
    ["1 cup rice flour", "1 cup urad dal", "1 tsp salt", "2 Tbsp oil", "1 onion"],
    "b.txt",
)


def test_matching_lines_share_a_row_and_the_line_with_an_amount_is_the_default():
    rows = ingredient_rows(CREPES, WRAPS)

    assert [(r["left"], r["right"]) for r in rows] == [
        ("1 cup rice flour", "1 cup rice flour"),
        ("1 cup urad dal", "1 cup urad dal"),
        ("salt to taste", "1 tsp salt"),
        ("oil", "2 Tbsp oil"),
        (None, "1 onion"),
    ]
    assert [r["same"] for r in rows] == [True, True, False, False, False]
    assert [r["default"] for r in rows] == ["left", "left", "right", "right", "right"]


def test_the_left_line_stays_the_default_when_both_or_neither_have_an_amount():
    both = ingredient_rows(recipe("A", ["1 tsp salt"]), recipe("B", ["2 tsp salt"]))
    neither = ingredient_rows(recipe("A", ["salt to taste"]), recipe("B", ["salt"]))
    assert both[0]["default"] == neither[0]["default"] == "left"


def test_a_line_only_the_left_has_stays_and_one_only_the_right_has_goes_after_its_neighbour():
    left = recipe("A", ["1 cup rice", "1 cup lentils", "oil"])
    right = recipe("B", ["water", "1 cup rice", "1 onion", "2 Tbsp oil", "1 cup lentils"])

    rows = ingredient_rows(left, right)

    assert [(r["left"], r["right"]) for r in rows] == [
        (None, "water"),
        ("1 cup rice", "1 cup rice"),
        (None, "1 onion"),
        ("1 cup lentils", "1 cup lentils"),
        ("oil", "2 Tbsp oil"),
    ]


def test_a_group_heading_is_matched_to_the_same_heading_only():
    rows = ingredient_rows(
        recipe("A", ["Sauce:", "1 cup oil"]), recipe("B", ["Sauce:", "1 cup lemon oil"])
    )
    assert rows[0]["same"] is True


def test_fields_default_to_the_left_unless_it_is_empty_and_both_for_tags_and_notes():
    left = recipe("A", ["1 cup rice"], tags=["vegan"], notes="Chill.", credit=None)
    right = recipe("B", ["1 cup rice"], tags=["quick"], notes="Salt it.", credit="A Cookbook")

    rows = {r["name"]: r for r in field_rows(left, right)}

    assert rows["title"]["default"] == "left"
    assert rows["credit"]["default"] == "right"  # the left has none
    assert rows["tags"]["default"] == rows["notes"]["default"] == "both"
    assert rows["instructions"]["same"] is True
    assert rows["meal_type"]["same"] is True


def test_the_picks_make_the_merged_form():
    right = recipe("Dosa Wraps", ["1 tsp salt"], tags=["quick"], notes="Salt it.", credit="Book")
    left = recipe("Dosa Crepes", ["salt to taste"], tags=["vegan"], notes="Chill.")
    chosen, ingredients = picks_from({"pick_title": "right", "ing_0": "right"}, left, right)

    values = merged_form(left, right, chosen, ingredients)

    assert values["title"] == "Dosa Wraps"
    assert values["ingredients"] == "1 tsp salt"
    assert values["tags"] == "vegan, quick"
    assert values["notes"] == "Chill.\n\nSalt it."
    assert values["credit"] == "Book"


def test_both_leave_out_and_unknown_picks():
    chosen, picks = picks_from(
        {"ing_2": "both", "ing_3": "none", "ing_4": "left", "pick_title": "banana"}, CREPES, WRAPS
    )
    assert chosen["title"] == "left"  # an unknown pick is the default
    assert picks == ["left", "left", "both", "none", "right"]  # ing_4 has no left line

    values = merged_form(CREPES, WRAPS, chosen, picks)

    assert values["ingredients"].splitlines() == [
        "1 cup rice flour",
        "1 cup urad dal",
        "salt to taste",
        "1 tsp salt",
        "1 onion",
    ]


def test_the_merged_recipe_goes_through_the_same_checks_as_an_edit():
    chosen, picks = picks_from({}, CREPES, WRAPS)
    values = merged_form(CREPES, WRAPS, chosen, picks)
    cleaned, errors = parse_form(values)
    assert errors == {}

    merged = with_sources(apply_edit(CREPES, cleaned), WRAPS)

    assert [i["raw_text"] for i in merged["ingredients"]] == [
        "1 cup rice flour",
        "1 cup urad dal",
        "1 tsp salt",
        "2 Tbsp oil",
        "1 onion",
    ]
    assert [s["file_path"] for s in merged["sources"]] == ["a.txt", "b.txt"]
    assert merged["content_hash"] == compute_content_hash(merged)
    assert validate_recipe(merged) == []

    none_left = {f"ing_{i}": "none" for i in range(5)}
    _, no_ingredients = parse_form(
        merged_form(CREPES, WRAPS, *picks_from(none_left, CREPES, WRAPS))
    )
    assert "ingredients" in no_ingredients


@pytest.mark.parametrize("same_file", [True, False])
def test_a_source_file_both_recipes_have_is_listed_once(same_file):
    other = recipe("B", ["1 cup rice"], "a.txt" if same_file else "b.txt")
    merged = with_sources(recipe("A", ["1 cup rice"]), other)
    assert len(merged.get("sources", [{}])) == (1 if same_file else 2)
