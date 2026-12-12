import json

import pytest

from meal_plan import (
    MealPlanError,
    aggregate_groceries,
    format_quantity,
    load_manifest,
    load_selected_recipes,
    scale_recipe,
    validate_manifest,
)


def manifest(**overrides):
    value = {
        "duration_days": 7,
        "target_servings": 10,
        "menu": {"Breakfast": ["Oat Bake"], "Dinner": ["Lentil Cheelas"]},
        "recipe_ids": ["oat-bake"],
    }
    return {**value, **overrides}


def recipe(*, servings=8, ingredients=None, recipe_id="oat-bake", title="Oat Bake"):
    return {
        "id": recipe_id,
        "title": title,
        "servings": servings,
        "ingredients": ingredients
        or [
            {
                "name": "egg",
                "normalized_name": "egg",
                "quantity": 4,
                "unit": None,
                "notes": None,
            },
            {
                "name": "apple",
                "normalized_name": "apple",
                "quantity": 1,
                "unit": None,
                "notes": None,
            },
            {
                "name": "rolled oats",
                "normalized_name": "rolled oat",
                "quantity": 1.5,
                "unit": "cup",
                "notes": None,
            },
        ],
        "instructions": ["Mix and bake."],
    }


def test_manifest_keeps_duration_and_target_servings_independent():
    parsed = validate_manifest(manifest())

    assert parsed.duration_days == 7
    assert parsed.target_servings == 10
    assert parsed.menu["Breakfast"] == ["Oat Bake"]


@pytest.mark.parametrize(
    "values, message",
    [
        ({"duration_days": 0}, "duration_days"),
        ({"target_servings": 2.5}, "target_servings"),
        ({"recipe_ids": ["oat-bake", "oat-bake"]}, "duplicates"),
        ({"menu": {"Breakfast": []}}, "menu.Breakfast"),
        ({"recipe_links": {"missing": "oat-bake"}}, "not present in the menu"),
        ({"recipe_links": {"Oat Bake": "other"}}, "unselected recipe"),
        ({"additional_groceries": [{"name": "berries", "quantity_per_serving": 0}]}, "positive"),
        ({"serving_overrides": {"other": 8}}, "unselected recipe"),
        ({"serving_overrides": {"oat-bake": 0}}, "positive number"),
        (
            {
                "grocery_sections": {"Produce": ["apple"], "Pantry": ["Apple"]},
                "menu": {"Breakfast": ["Oat Bake"]},
            },
            "more than one",
        ),
    ],
)
def test_invalid_manifest_is_rejected(values, message):
    with pytest.raises(MealPlanError, match=message):
        validate_manifest(manifest(**values))


def test_load_manifest_reports_invalid_json(tmp_path):
    path = tmp_path / "menu.json"
    path.write_text("{", encoding="utf-8")

    with pytest.raises(MealPlanError, match="Invalid JSON"):
        load_manifest(path)


def test_scale_recipe_calculates_factor_rounds_countable_items_and_preserves_input():
    source = recipe()

    scaled = scale_recipe(source, 10)

    assert scaled.original_servings == 8
    assert scaled.target_servings == 10
    assert scaled.scale_factor == 1.25
    assert scaled.ingredients[0].quantity == 5
    assert scaled.ingredients[1].quantity == 1
    assert scaled.ingredients[1].adjustment == "rounded from 1 1/4 to 1"
    assert scaled.ingredients[2].quantity == 1.875
    assert source["ingredients"][0]["quantity"] == 4
    assert source["ingredients"][1]["quantity"] == 1


def test_scale_recipe_requires_a_valid_original_yield():
    with pytest.raises(MealPlanError, match="no usable original serving yield or override"):
        scale_recipe(recipe(servings=None), 10)
    with pytest.raises(MealPlanError, match="no usable original serving yield or override"):
        scale_recipe(recipe(servings=0), 10)


def test_scale_recipe_accepts_and_labels_an_explicit_yield_override():
    scaled = scale_recipe(
        recipe(servings=None),
        10,
        original_servings_override=8,
        yield_note="estimated from the recipe's nutrition notes",
    )

    assert scaled.original_servings == 8
    assert scaled.yield_source == "manifest override"
    assert scaled.yield_note == "estimated from the recipe's nutrition notes"
    assert scaled.scale_factor == 1.25


def test_scale_recipe_keeps_unspecified_quantities_and_notes_them():
    source = recipe(
        ingredients=[
            {
                "name": "water",
                "normalized_name": "water",
                "quantity": None,
                "unit": None,
                "notes": "as needed",
            },
            {
                "name": "salt",
                "normalized_name": "salt",
                "quantity": None,
                "unit": None,
                "notes": "to taste",
                "kind": "to_taste",
            },
        ]
    )

    scaled = scale_recipe(source, 10)

    assert [ingredient.quantity for ingredient in scaled.ingredients] == [None, None]
    assert scaled.scale_notes == [
        "water: amount unspecified; left as written",
        "salt: amount unspecified; left as written",
    ]


def test_format_quantity_uses_cooking_fractions():
    assert format_quantity(1.875) == "1 7/8"
    assert format_quantity(2.0) == "2"


def test_grocery_aggregation_combines_matching_units_and_preserves_optional_status():
    first = scale_recipe(
        recipe(
            ingredients=[
                {
                    "name": "rolled oats",
                    "normalized_name": "rolled oat",
                    "quantity": 1,
                    "unit": "cup",
                    "notes": None,
                },
                {
                    "name": "apple",
                    "normalized_name": "apple",
                    "quantity": 2,
                    "unit": None,
                    "notes": "optional",
                },
                {
                    "name": "walnut",
                    "normalized_name": "walnut",
                    "quantity": 1,
                    "unit": "cup",
                    "notes": "optional",
                },
            ]
        ),
        8,
    )
    second = scale_recipe(
        recipe(
            recipe_id="oat-bake-2",
            ingredients=[
                {
                    "name": "oat",
                    "normalized_name": "rolled oat",
                    "quantity": 2,
                    "unit": "cup",
                    "notes": None,
                },
                {
                    "name": "rolled oats",
                    "normalized_name": "rolled oat",
                    "quantity": 1,
                    "unit": "tbsp",
                    "notes": None,
                },
                {
                    "name": "apple",
                    "normalized_name": "apple",
                    "quantity": 1,
                    "unit": None,
                    "notes": None,
                },
                {
                    "name": "walnuts",
                    "normalized_name": "walnut",
                    "quantity": 1,
                    "unit": "cup",
                    "notes": "optional",
                },
            ],
        ),
        8,
    )

    groceries = aggregate_groceries([first, second], {"Produce": ["apple"]})

    assert [(item.name, item.quantity, item.unit) for item in groceries] == [
        ("rolled oat", 3.0, "cup"),
        ("apple", 3.0, None),
        ("walnut", 2.0, "cup"),
        ("rolled oat", 1.0, "tbsp"),
    ]
    assert groceries[1].category == "Produce"
    assert not groceries[1].optional
    assert groceries[2].optional
    assert groceries[0].category == "Other"


def test_grocery_aggregation_scales_manifest_additions_and_fills_an_unspecified_recipe_amount():
    source = recipe(
        ingredients=[
            {
                "name": "avocado (optional)",
                "normalized_name": "avocado",
                "quantity": None,
                "unit": None,
                "notes": "optional",
            },
            {
                "name": "water",
                "normalized_name": "water",
                "quantity": 1,
                "unit": "cup",
                "notes": None,
            },
        ]
    )
    scaled = scale_recipe(source, 10)
    parsed = validate_manifest(
        manifest(
            additional_groceries=[
                {
                    "name": "avocado",
                    "quantity_per_serving": 0.25,
                    "unit": None,
                    "category": "Produce",
                },
                {
                    "name": "raspberries",
                    "quantity_per_serving": 1 / 3,
                    "unit": "cup",
                    "category": "Produce",
                },
                {
                    "name": "almond milk",
                    "quantity_per_serving": 1,
                    "unit": "cup",
                    "category": "Pantry",
                },
            ]
        )
    )

    groceries = aggregate_groceries(
        [scaled],
        parsed.grocery_sections,
        parsed.additional_groceries,
        parsed.target_servings,
    )

    assert [item.name for item in groceries] == ["avocado", "raspberries", "almond milk"]
    assert [item.unit for item in groceries] == [None, "cup", "cup"]
    assert [item.quantity for item in groceries] == pytest.approx([2.5, 10 / 3, 10])
    assert groceries[0].category == "Produce"
    assert not groceries[0].optional


def test_load_selected_recipes_finds_ids_and_reports_missing_or_ambiguous(tmp_path):
    recipe_dir = tmp_path / "recipes"
    recipe_dir.mkdir()
    (recipe_dir / "one.json").write_text(json.dumps(recipe()), encoding="utf-8")

    assert load_selected_recipes(recipe_dir, ["oat-bake"])["oat-bake"]["title"] == "Oat Bake"
    with pytest.raises(MealPlanError, match="not found"):
        load_selected_recipes(recipe_dir, ["missing"])

    duplicate_dir = tmp_path / "duplicates"
    duplicate_dir.mkdir()
    (duplicate_dir / "one.json").write_text(json.dumps(recipe()), encoding="utf-8")
    (duplicate_dir / "two.json").write_text(json.dumps(recipe()), encoding="utf-8")
    with pytest.raises(MealPlanError, match="not unique"):
        load_selected_recipes(duplicate_dir, ["oat-bake"])
