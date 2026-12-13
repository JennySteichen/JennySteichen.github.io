import json

import pytest

from meal_plan import (
    MealPlanError,
    aggregate_groceries,
    format_quantity,
    load_manifest,
    load_recipes_by_title,
    scale_recipe,
    validate_manifest,
)


def manifest(**overrides):
    value = {
        "duration_days": 7,
        "target_servings": 10,
        "menu": {"Breakfast": ["Oat Bake"], "Dinner": ["Lentil Cheelas"]},
        "recipes": ["Oat Bake"],
    }
    return {**value, **overrides}


def recipe(
    *, servings=8, ingredients=None, recipe_id="oat-bake", title="Oat Bake", meal_type="Breakfasts"
):
    return {
        "id": recipe_id,
        "title": title,
        "meal_type": meal_type,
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
        ({"recipes": ["Oat Bake", "oat  bake"]}, "duplicates"),
        ({"recipe_ids": ["oat-bake"]}, "no longer used"),
        ({"menu": {"Breakfast": []}}, "menu.Breakfast"),
        ({"recipe_links": {"missing": "Oat Bake"}}, "not present in the menu"),
        ({"recipe_links": {"Oat Bake": "Other"}}, "not listed under recipes"),
        ({"additional_groceries": []}, "write each item as a menu line"),
        ({"recipe_links": {"Oat Bake": ""}}, "not listed under recipes"),
        ({"serving_overrides": {"Other": 8}}, "not listed under recipes"),
        ({"serving_overrides": {"Oat Bake": 0}}, "positive number"),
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


def test_grocery_aggregation_scales_menu_lines_and_fills_an_unspecified_recipe_amount():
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
            menu={
                "Breakfast": [
                    "Oat Bake",
                    "1/4 avocado per serving",
                    "1/3 cup raspberries per serving",
                    "1 cup almond milk per person",
                    "2 lemons",
                ]
            },
            grocery_sections={"Produce": ["avocado", "raspberries", "lemon"]},
        )
    )

    groceries = aggregate_groceries(
        [scaled],
        parsed.grocery_sections,
        parsed.menu_groceries,
        parsed.target_servings,
    )

    assert [item.name for item in groceries] == [
        "avocado",
        "raspberries",
        "almond milk",
        "lemons",
    ]
    assert [item.unit for item in groceries] == [None, "cup", "cup", None]
    # Per serving or per person: times 10 servings. No 'per serving': bought once.
    assert [item.quantity for item in groceries] == pytest.approx([2.5, 10 / 3, 10, 2])
    assert [item.category for item in groceries] == ["Produce", "Produce", "Other", "Produce"]
    assert not groceries[0].optional
    assert parsed.warnings == []


def test_a_menu_line_without_an_amount_goes_on_the_grocery_list_with_a_warning():
    parsed = validate_manifest(manifest(menu={"Snacks": ["Oat Bake", "Fresh fruit"]}))

    assert [(g.name, g.quantity) for g in parsed.menu_groceries] == [("fresh fruit", None)]
    assert parsed.warnings == [
        "Menu line 'Fresh fruit' is not a recipe and has no amount; "
        "it is on the grocery list as written."
    ]


def test_already_have_lines_add_nothing_and_leave_their_recipe_out():
    parsed = validate_manifest(
        manifest(
            menu={
                "Breakfast": ["Seedy granola (already have)", "Oat Bake (Already Have)"],
                "Dinner": ["Vegetable tacos (have)", "Lentil Cheelas"],
            },
            recipes=["Oat Bake", "Lentil Cheelas"],
            recipe_links={"Vegetable tacos (have)": "Veggie Tacos"},
        )
    )

    # Granola has no recipe; Veggie Tacos needn't be under recipes; Oat Bake is
    # recognized by its title and left out because it is only 'already have'.
    assert parsed.menu_groceries == []
    assert parsed.recipe_links == {
        "Vegetable tacos (have)": "Veggie Tacos",
        "Oat Bake (Already Have)": "Oat Bake",
        "Lentil Cheelas": "Lentil Cheelas",
    }
    assert parsed.already_have_recipes == ["Oat Bake"]
    assert parsed.printed_recipes == ["Lentil Cheelas"]


def test_a_recipe_you_have_for_one_meal_but_make_for_another_is_printed():
    parsed = validate_manifest(
        manifest(
            menu={"Breakfast": ["Oat Bake (already have)"], "Snacks": ["Oat Bake bars"]},
            recipe_links={"Oat Bake bars": "Oat Bake"},
        )
    )

    assert parsed.already_have_recipes == []
    assert parsed.printed_recipes == ["Oat Bake"]


def write_recipes(folder, *recipes):
    folder.mkdir()
    for number, source in enumerate(recipes):
        (folder / f"{number}.json").write_text(json.dumps(source), encoding="utf-8")
    return folder


def test_recipes_are_found_by_title_ignoring_case_and_spaces(tmp_path):
    folder = write_recipes(tmp_path / "recipes", recipe())

    found, warnings = load_recipes_by_title(folder, ["oat  BAKE"])

    assert found["oat  BAKE"]["id"] == "oat-bake"
    assert warnings == []
    with pytest.raises(MealPlanError, match="not found: Lentil Cheelas"):
        load_recipes_by_title(folder, ["Lentil Cheelas"])


def test_a_title_in_several_sections_warns_and_prefers_a_shown_section(tmp_path):
    folder = write_recipes(
        tmp_path / "recipes",
        recipe(recipe_id="crepes-testing", title="Chickpea Crepes", meal_type="Testing"),
        recipe(recipe_id="crepes-breakfasts", title="Chickpea Crepes", meal_type="Breakfasts"),
    )

    found, warnings = load_recipes_by_title(folder, ["Chickpea Crepes"], frozenset({"Testing"}))

    assert found["Chickpea Crepes"]["id"] == "crepes-breakfasts"
    assert warnings == [
        "'Chickpea Crepes' matches 2 recipes (Breakfasts, Testing); using the one in "
        "Breakfasts. Write 'Chickpea Crepes [Section]' to choose."
    ]


def test_a_section_in_brackets_chooses_the_copy(tmp_path):
    folder = write_recipes(
        tmp_path / "recipes",
        recipe(recipe_id="crepes-testing", title="Chickpea Crepes", meal_type="Testing"),
        recipe(recipe_id="crepes-breakfasts", title="Chickpea Crepes", meal_type="Breakfasts"),
    )

    found, warnings = load_recipes_by_title(
        folder, ["Chickpea Crepes [testing]"], frozenset({"Testing"})
    )

    assert found["Chickpea Crepes [testing]"]["id"] == "crepes-testing"
    assert warnings == []


def test_numbered_siblings_are_named_in_a_warning(tmp_path):
    folder = write_recipes(
        tmp_path / "recipes",
        recipe(recipe_id="soup", title="Tortilla Soup", meal_type="Main Dishes"),
        recipe(recipe_id="soup-2", title="Tortilla Soup 2", meal_type="Main Dishes"),
        recipe(recipe_id="soup-test", title="Tortilla Soup 3", meal_type="Testing"),
    )

    found, warnings = load_recipes_by_title(folder, ["Tortilla Soup 2"])

    assert found["Tortilla Soup 2"]["id"] == "soup-2"
    assert warnings == [
        "'Tortilla Soup 2' is one of several Main Dishes recipes with this name "
        "(also Tortilla Soup); check that it is the version you want."
    ]


def test_two_entries_for_the_same_recipe_are_rejected(tmp_path):
    folder = write_recipes(tmp_path / "recipes", recipe())

    with pytest.raises(MealPlanError, match="same recipe"):
        load_recipes_by_title(folder, ["Oat Bake", "Oat Bake [Breakfasts]"])


def test_links_and_overrides_name_recipes_by_title():
    parsed = validate_manifest(
        manifest(
            recipe_links={"Oat Bake": "oat bake"},
            serving_overrides={"OAT BAKE": 8},
            yield_override_notes={"Oat Bake": "one pan"},
        )
    )

    assert parsed.recipe_links == {"Oat Bake": "Oat Bake"}
    assert parsed.serving_overrides == {"Oat Bake": 8.0}
    assert parsed.yield_override_notes == {"Oat Bake": "one pan"}


def test_duration_is_optional_and_one_recipe_line_is_a_single_recipe():
    parsed = validate_manifest(
        {"target_servings": 4, "menu": {"Dinner": ["oat bake"]}, "recipes": ["Oat Bake"]}
    )

    assert parsed.duration_days is None
    assert parsed.is_single_recipe
    assert not validate_manifest(manifest()).is_single_recipe  # two menu lines
