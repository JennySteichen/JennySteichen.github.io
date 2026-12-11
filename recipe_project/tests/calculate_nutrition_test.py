"""
Tests for calculated nutrition (calculate_nutrition.py), against a tiny
in-memory index -- the FoodData Central files aren't needed.

Run from recipe_project/:  python -m pytest
"""

import pytest

from calculate_nutrition import (
    _tokenize,
    calculate_recipe_nutrition,
    convert_to_grams,
    match_food,
)
from schema_validator import validate_recipe

ALL_FIELDS = {
    "calories_kcal": 0,
    "carbohydrates_g": 0,
    "fiber_g": 0,
    "sugar_g": 0,
    "sugar_alcohols_g": 0,
    "protein_g": 0,
    "fat_g": 0,
    "saturated_fat_g": 0,
    "sodium_mg": 0,
    "cholesterol_mg": 0,
}


def food(fdc_id, description, per_100g, portions=None, category_id=20):
    entry = {
        "fdc_id": fdc_id,
        "description": description,
        "category_id": category_id,
        "per_100g": {**ALL_FIELDS, **per_100g},
        "portions": portions or {},
    }
    entry["_tokens"] = _tokenize(description)
    return entry


OATS = food("1", "Oats, rolled", {"calories_kcal": 380, "protein_g": 13}, {"cup": 80})
HONEY = food("2", "Honey", {"calories_kcal": 300, "sugar_g": 80})  # no portion weights
INDEX = {"foods": [OATS, HONEY]}


def ingredient(raw_text, name, quantity, unit, kind=None):
    ing = {
        "raw_text": raw_text,
        "name": name,
        "normalized_name": name,
        "quantity": quantity,
        "unit": unit,
        "notes": None,
    }
    if kind is not None:
        ing["kind"] = kind
    return ing


def recipe_with(ingredients, servings=None):
    return {
        "id": "test",
        "title": "Test",
        "author": None,
        "contributor": None,
        "meal_type": "Breakfast",
        "source": {"file_path": "t.txt", "file_type": "txt"},
        "content_hash": "h",
        "servings": servings,
        "time": {"prep_minutes": None, "cook_minutes": None},
        "ingredients": ingredients,
        "instructions": [],
        "tags": [],
        "nutrition": None,
    }


def calculate(ingredients, servings=None):
    recipe = recipe_with(ingredients, servings)
    recipe["nutrition"] = calculate_recipe_nutrition(recipe, INDEX)
    assert validate_recipe(recipe) == []
    return recipe["nutrition"]


def test_every_ingredient_known_gives_per_serving_amounts():
    nutrition = calculate(
        [
            ingredient("2 cups rolled oats", "rolled oats", 2, "cup"),
            ingredient("4 oz honey", "honey", 4, "oz"),
        ],
        servings=4,
    )
    assert (nutrition["status"], nutrition["basis"], nutrition["servings"]) == (
        "calculated",
        "serving",
        4,
    )
    # 160 g oats -> 608 kcal; 113.4 g honey -> 340.2 kcal; / 4 servings.
    assert nutrition["amounts"]["calories_kcal"] == pytest.approx(237.05, abs=0.01)
    assert nutrition["unmatched_ingredients"] == []


def test_no_servings_gives_whole_recipe_amounts_not_divided_by_one_serving():
    nutrition = calculate([ingredient("1 cup rolled oats", "rolled oats", 1, "cup")])
    assert (nutrition["status"], nutrition["basis"], nutrition["servings"]) == (
        "calculated",
        "recipe",
        None,
    )
    assert nutrition["amounts"]["calories_kcal"] == 304


def test_one_unknown_ingredient_makes_it_unavailable_not_partial():
    nutrition = calculate(
        [
            ingredient("1 cup rolled oats", "rolled oats", 1, "cup"),
            ingredient("7 cups puffed amaranth", "amaranth, puffed", 7, "cup"),
        ],
        servings=2,
    )
    assert nutrition["status"] == "unavailable"
    assert nutrition["amounts"] is None
    assert nutrition["basis"] is None
    assert nutrition["unmatched_ingredients"] == ["7 cups puffed amaranth"]


def test_volume_without_the_foods_own_weight_is_unknown_not_water():
    # Honey has no cup weight in the index: no 1 g/mL guess.
    nutrition = calculate([ingredient("1 tbsp honey", "honey", 1, "tbsp")])
    assert nutrition["status"] == "unavailable"
    assert nutrition["unmatched_ingredients"] == ["1 tbsp honey"]


def test_missing_quantity_is_unknown():
    nutrition = calculate([ingredient("rolled oats", "rolled oats", None, None)])
    assert nutrition["status"] == "unavailable"


def test_to_taste_is_excluded_and_listed_and_headings_are_skipped():
    nutrition = calculate(
        [
            ingredient("Topping", "topping", None, None, kind="heading"),
            ingredient("1 cup rolled oats", "rolled oats", 1, "cup"),
            ingredient("salt to taste", "salt", None, None, kind="to_taste"),
        ]
    )
    assert nutrition["status"] == "calculated"
    assert nutrition["excluded_ingredients"] == ["salt to taste"]


def test_nothing_counted_is_unavailable():
    nutrition = calculate([ingredient("salt to taste", "salt", None, None, kind="to_taste")])
    assert nutrition["status"] == "unavailable"
    assert nutrition["amounts"] is None


def test_nutrient_a_food_lacks_is_unknown_not_zero():
    no_sodium = food("3", "Raisins", {"calories_kcal": 300}, {"cup": 145})
    del no_sodium["per_100g"]["sodium_mg"]
    recipe = recipe_with([ingredient("1 cup raisins", "raisin", 1, "cup")])
    nutrition = calculate_recipe_nutrition(recipe, {"foods": [no_sodium]})
    assert nutrition["status"] == "calculated"
    assert nutrition["amounts"]["sodium_mg"] is None
    assert nutrition["amounts"]["calories_kcal"] == 435


@pytest.mark.parametrize(
    "quantity, unit, expected",
    [
        (2, "oz", 56.699),
        (1, "lb", 453.592),
        (0.5, "cup", 40),
        (None, "cup", None),
        (1, None, None),
        (2, "pinch", None),
    ],
)
def test_convert_to_grams(quantity, unit, expected):
    grams = convert_to_grams(quantity, unit, OATS)
    assert grams == (pytest.approx(expected) if expected is not None else None)


def test_match_prefers_plain_ingredient_over_prepared_dish():
    bread = food("4", "Bread, cinnamon", {}, category_id=18)
    spice = food("5", "Spices, cinnamon, ground", {})
    best, count = match_food("cinnamon", {"foods": [bread, spice]})
    assert best is spice
    assert count == 2
    assert match_food("dragonfruit", {"foods": [bread, spice]}) == (None, 0)
    assert match_food("and", {"foods": [bread]}) == (None, 0)


def test_net_carbs_are_carbs_minus_fiber_minus_sugar_alcohols():
    grain = food("6", "Grain, test", {"carbohydrates_g": 60, "fiber_g": 10}, {"cup": 100})
    recipe = recipe_with([ingredient("1 cup test grain", "test grain", 1, "cup")])
    nutrition = calculate_recipe_nutrition(recipe, {"foods": [grain]})
    assert nutrition["amounts"]["net_carbs_g"] == 50
    assert nutrition["derived_fields"] == ["net_carbs_g"]


def test_missing_sugar_alcohols_count_as_zero_for_usda_foods():
    grain = food("6", "Grain, test", {"carbohydrates_g": 60, "fiber_g": 10}, {"cup": 100})
    del grain["per_100g"]["sugar_alcohols_g"]  # no USDA food records them
    recipe = recipe_with([ingredient("1 cup test grain", "test grain", 1, "cup")])
    nutrition = calculate_recipe_nutrition(recipe, {"foods": [grain]})
    assert nutrition["amounts"]["sugar_alcohols_g"] == 0
    assert nutrition["amounts"]["net_carbs_g"] == 50


def test_missing_fiber_is_zero_only_when_the_food_has_no_carbohydrate():
    oil = food("7", "Oil, olive", {"carbohydrates_g": 0, "fat_g": 100}, {"tbsp": 13.5})
    seed = food("8", "Seeds, test", {"carbohydrates_g": 20}, {"tbsp": 10})
    for entry in (oil, seed):
        del entry["per_100g"]["fiber_g"]
    index = {"foods": [oil, seed]}

    only_oil = recipe_with([ingredient("1 tbsp olive oil", "olive oil", 1, "tbsp")])
    assert calculate_recipe_nutrition(only_oil, index)["amounts"]["net_carbs_g"] == 0

    with_seed = recipe_with(
        [
            ingredient("1 tbsp olive oil", "olive oil", 1, "tbsp"),
            ingredient("1 tbsp test seeds", "test seeds", 1, "tbsp"),
        ]
    )
    amounts = calculate_recipe_nutrition(with_seed, index)["amounts"]
    assert amounts["fiber_g"] is None
    assert amounts["net_carbs_g"] is None
    assert amounts["carbohydrates_g"] == 2
