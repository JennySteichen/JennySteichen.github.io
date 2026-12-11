"""
Tests for calculated nutrition (calculate_nutrition.py), against a tiny
in-memory index -- the FoodData Central files aren't needed.

Run from recipe_project/:  python -m pytest
"""

import pytest

import calculate_nutrition
from calculate_nutrition import (
    INDEX_VERSION,
    _portions,
    _tokenize,
    calculate_recipe_nutrition,
    convert_to_grams,
    is_plain_water,
    load_or_build_index,
    match_food,
    portion_unit,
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


# -------------------------
# Units (Phase 4)
# -------------------------

ONION = food(
    "9",
    "Onions, raw",
    {"calories_kcal": 40},
    {"cup": 160, "large": 150, "medium": 110, "small": 70},
)
GARLIC = food("10", "Garlic, raw", {"calories_kcal": 149}, {"clove": 3, "tsp": 2.8})
EGG = food("11", "Egg, whole, raw, fresh", {"calories_kcal": 143}, {"large": 50, "medium": 44})
BAY = food("12", "Spices, bay leaf", {}, {"tsp": 0.6})


@pytest.mark.parametrize(
    "quantity, unit, entry, expected",
    [
        (200, "g", OATS, 200),
        (1, "kg", OATS, 1000),
        (2, "tbsp", OATS, 10),  # the food's cup weight, 16 tbsp to the cup
        (236.588, "ml", OATS, 80),
        (1, "quart", OATS, 320),
        (2, "clove", GARLIC, 6),
        (1, "large", ONION, 150),
        (1, "small", ONION, 70),
        (2, None, ONION, 220),  # no size: USDA medium
        (2, None, EGG, 100),  # eggs: large by recipe convention
        (3, None, BAY, None),  # no medium portion: unknown
        (1, "clove", ONION, None),  # no clove portion for onion
        (1, "can", OATS, None),  # can sizes vary
        # Any volume portion gives the food's density: 2.8 g per tsp, 48 tsp per cup.
        (1, "cup", GARLIC, 2.8 * 48),
    ],
)
def test_convert_units(quantity, unit, entry, expected):
    grams = convert_to_grams(quantity, unit, entry)
    if expected is None:
        assert grams is None
    else:
        assert grams == pytest.approx(expected, rel=1e-3)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("cup", ("cup", True)),
        ("cup, chopped", ("cup", False)),
        ("cups", ("cup", True)),
        ('medium (2-1/2" dia)', ("medium", False)),
        ("cloves", ("clove", True)),
        ("tbsp chopped", ("tbsp", False)),
        ("fl oz", ("fl oz", True)),
        ("tablespoon", ("tbsp", True)),
        ("lemon yields", (None, False)),
        ("", (None, False)),
        ('1" piece', (None, False)),
    ],
)
def test_portion_unit(text, expected):
    assert portion_unit(text) == expected


def write_csv(path, header, rows):
    lines = [",".join(header)] + [",".join(f'"{v}"' for v in row) for row in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_portions_read_sr_legacy_modifiers_and_prefer_the_plain_one(tmp_path):
    write_csv(
        tmp_path / "measure_unit.csv", ["id", "name"], [["1000", "cup"], ["9999", "undetermined"]]
    )
    header = ["id", "fdc_id", "amount", "measure_unit_id", "modifier", "gram_weight"]
    write_csv(
        tmp_path / "food_portion.csv",
        header,
        [
            ["1", "onion", "1.0", "9999", "cup, chopped", "160.0"],
            ["2", "onion", "1.0", "9999", "cup", "150.0"],  # plain wins
            ["3", "onion", "1.0", "9999", "cup, sliced", "115.0"],
            ["4", "onion", "1.0", "9999", 'medium (2-1/2"" dia)', "110.0"],
            ["5", "garlic", "3.0", "9999", "cloves", "9.0"],
            ["6", "garlic", "1.0", "9999", "lemon yields", "48.0"],  # not a unit
            ["7", "kale", "1.0", "1000", "", "67.0"],  # Foundation: unit in the id
            ["8", "kale", "0.0", "9999", "tbsp", "4.0"],  # bad amount
            ["9", "other", "1.0", "9999", "cup", "99.0"],  # not a wanted food
        ],
    )
    portions = _portions(tmp_path, {"onion", "garlic", "kale"})
    assert portions == {
        "onion": {"cup": 150.0, "medium": 110.0},
        "garlic": {"clove": 3.0},
        "kale": {"cup": 67.0},
    }


def test_an_old_cache_is_rebuilt(tmp_path, monkeypatch):
    cache = tmp_path / "index.json"
    cache.write_text('{"foods": []}', encoding="utf-8")  # no version: built by older code
    built = {
        "version": INDEX_VERSION,
        "foods": [{"description": "Honey", "per_100g": {}, "portions": {}}],
    }
    monkeypatch.setattr(calculate_nutrition, "build_nutrition_index", lambda fdc_dir: built)

    index = load_or_build_index(tmp_path, cache)

    assert [f["description"] for f in index["foods"]] == ["Honey"]
    assert '"version"' in cache.read_text(encoding="utf-8")
    again = load_or_build_index(tmp_path, cache)  # current version: loaded, not rebuilt
    assert again["foods"][0]["_tokens"] == {"honey"}


@pytest.mark.parametrize(
    "name, expected",
    [
        ("water", True),
        ("warm water", True),
        ("water (approximately)", True),
        ("coconut water", False),
        ("water chestnuts", False),
        ("", False),
    ],
)
def test_is_plain_water(name, expected):
    assert is_plain_water(name) is expected


def test_water_adds_nothing_whatever_the_amount():
    nutrition = calculate(
        [
            ingredient("1 cup rolled oats", "rolled oats", 1, "cup"),
            ingredient("Water", "water", None, None),
            ingredient("2 c warm water", "warm water", 2, "cup"),
        ]
    )
    assert nutrition["status"] == "calculated"
    assert nutrition["amounts"]["calories_kcal"] == 304
