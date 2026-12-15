"""
Tests for calculated nutrition (calculate_nutrition.py), against a tiny
in-memory index -- the FoodData Central files aren't needed.

Run from recipe_project/:  python -m pytest
"""

import pytest

from astras_recipe_app import calculate_nutrition
from astras_recipe_app.calculate_nutrition import (
    ADDENDUM_PREFIX,
    INDEX_VERSION,
    _portions,
    _tokenize,
    alias_problems,
    calculate_recipe_nutrition,
    check_ingredient,
    convert_to_grams,
    find_food,
    is_plain_water,
    load_addendum,
    load_aliases,
    load_or_build_index,
    match_food,
    match_name,
    portion_unit,
)
from astras_recipe_app.config_utils import ConfigError
from astras_recipe_app.schema_validator import validate_recipe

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


def index_of(*foods, aliases=None):
    return {
        "foods": list(foods),
        "_by_id": {f["fdc_id"]: f for f in foods},
        "_aliases": aliases or {},
    }


def test_exact_match_may_add_only_neutral_words():
    honey = food("20", "Honey", {"calories_kcal": 304}, category_id=19)
    ham = food("21", "Ham, honey, smoked, cooked", {"calories_kcal": 120}, category_id=7)
    onion = food("22", "Onions, raw", {"calories_kcal": 40})
    index = index_of(honey, ham, onion)

    # Used to pick the ham: "Honey" is in a sweets category.
    assert find_food("honey", index).food is honey
    assert find_food("onions", index).food is onion
    assert find_food("onion", index).reason == "exact"


def test_no_exact_match_is_unknown_with_candidates_for_review():
    bread = food("4", "Bread, cinnamon", {}, category_id=18)
    spice = food("5", "Spices, cinnamon, ground", {})
    match = find_food("cinnamon", index_of(bread, spice))
    assert match.food is None
    assert match.reason == "no exact match"
    assert match.candidates == [spice, bread]  # fewest extra words first
    assert find_food("dragonfruit", index_of(bread)).reason == "no match"
    assert find_food("and", index_of(bread)).reason == "no match"


def test_exact_matches_that_differ_are_ambiguous():
    wheat = food("30", "Flour, wheat", {"calories_kcal": 364, "carbohydrates_g": 76})
    almond = food("31", "Flour, almond", {"calories_kcal": 571, "carbohydrates_g": 21})
    assert find_food("wheat flour", index_of(wheat, almond)).food is wheat

    plain_a = food("32", "Flour", {"calories_kcal": 364, "carbohydrates_g": 76})
    plain_b = food("33", "Flour, raw", {"calories_kcal": 571, "carbohydrates_g": 21})
    match = find_food("flour", index_of(plain_a, plain_b))
    assert (match.food, match.reason) == (None, "ambiguous")


def test_exact_matches_that_agree_use_the_plainest():
    a = food("34", "Garlic, raw", {"calories_kcal": 149, "carbohydrates_g": 33})
    b = food("35", "Garlic, fresh, raw", {"calories_kcal": 150, "carbohydrates_g": 33.2})
    assert find_food("garlic", index_of(b, a)).food is a


def test_fresh_or_dried_must_be_said():
    fresh = food("40", "Basil, fresh", {"calories_kcal": 23})
    dried = food("41", "Spices, basil, dried", {"calories_kcal": 233})
    index = index_of(fresh, dried)
    # "basil" alone could be either, which weigh very differently: review it.
    assert find_food("basil", index).reason == "no exact match"
    assert find_food("fresh basil", index).food is fresh
    assert find_food("dried basil", index).food is dried


def test_fresh_and_ground_needn_t_be_in_the_description():
    garlic = food("42", "Garlic, raw", {"calories_kcal": 149})
    pepper = food("43", "Spices, pepper, black", {"calories_kcal": 251})
    index = index_of(garlic, pepper)
    assert find_food("fresh garlic", index).food is garlic
    assert find_food("ground black pepper", index).food is pepper
    assert find_food("fresh", index).reason == "no match"


@pytest.mark.parametrize(
    "name, normalized, expected",
    [
        ("dried basil", "basil", "dried basil"),
        ("ground ginger", "ginger", "ground ginger"),
        ("fresh garlic", "garlic", "fresh garlic"),
        ("garlic, minced", "garlic", "garlic"),
        ("dried apples", "dried apple", "dried apple"),  # already in the name
    ],
)
def test_match_name_puts_back_identity_words(name, normalized, expected):
    assert match_name({"name": name, "normalized_name": normalized}) == expected


def test_dried_herb_is_not_counted_as_fresh():
    fresh = food("40", "Basil, fresh", {"calories_kcal": 23}, {"tsp": 0.5})
    dried = food("41", "Spices, basil, dried", {"calories_kcal": 233}, {"tsp": 0.7})
    ing = ingredient("1 tsp dried basil", "basil", 1, "tsp")
    ing["name"] = "dried basil"
    check = check_ingredient(ing, index_of(fresh, dried))
    assert (check.status, check.food) == ("ok", dried)


@pytest.mark.parametrize(
    "text, tokens",
    [
        ("potatoes", {"potato"}),
        ("Tomatoes, red", {"tomato", "red"}),
        ("bay leaves", {"bay", "leaf"}),
        ("bay leave", {"bay", "leaf"}),  # what the parser makes of "leaves"
        ("Olives, ripe", {"olive", "ripe"}),
    ],
)
def test_tokenize_folds_plurals(text, tokens):
    assert _tokenize(text) == tokens


def test_reviewed_alias_wins():
    spice = food("5", "Spices, cinnamon, ground", {})
    aliases = {frozenset({"cinnamon"}): {"name": "cinnamon", "fdc_id": "5"}}
    match = find_food("cinnamon", index_of(spice, aliases=aliases))
    assert (match.food, match.reason) == (spice, "alias")
    assert match_food("cinnamon", index_of(spice, aliases=aliases)) == (spice, 1)


def test_load_aliases_and_find_stale_entries(tmp_path):
    path = tmp_path / "aliases.yaml"
    path.write_text(
        "rolled oats:\n  fdc_id: 1\n  description: Oats, rolled\n"
        "cinnamon:\n  fdc_id: 99\n  description: Spices, cinnamon, ground\n"
        "honey:\n  fdc_id: 2\n  description: Honey, raw\n",
        encoding="utf-8",
    )
    aliases = load_aliases(path)
    assert aliases[frozenset({"rolled", "oat"})]["fdc_id"] == 1
    assert alias_problems(aliases, INDEX) == [
        "cinnamon: fdc_id 99 is not in the index",
        "honey: fdc_id 2 is 'Honey', not 'Honey, raw'",
    ]
    assert load_aliases(tmp_path / "missing.yaml") == {}


def test_the_reviewed_alias_file_is_well_formed():
    aliases = load_aliases()
    addendum = {food["fdc_id"]: food for food in load_addendum()}
    for entry in aliases.values():
        fdc_id = str(entry["fdc_id"])
        assert entry["description"], entry
        if fdc_id.startswith(ADDENDUM_PREFIX):
            assert addendum[fdc_id]["description"] == entry["description"], entry
        else:
            assert fdc_id.isdigit(), entry


def test_the_addendum_file_is_well_formed():
    foods = load_addendum()  # raises on a malformed entry
    assert foods
    for food in foods:
        assert food["fdc_id"].startswith(ADDENDUM_PREFIX)
        assert food["source"]


def test_building_the_index_without_the_usda_folder_is_a_clear_error(tmp_path):
    with pytest.raises(ValueError, match="nutritional_db_dir"):
        load_or_build_index(None, tmp_path / "no_cache.json")


def test_sea_salt_comes_from_the_addendum():
    foods = [{**food, "_tokens": _tokenize(food["description"])} for food in load_addendum()]
    index = index_of(*foods)
    match = find_food("sea salt", index)
    assert match.food is not None
    assert match.food["fdc_id"] == "addendum:sea-salt"
    recipe = recipe_with([ingredient("1 tsp sea salt", "sea salt", 1, "tsp")])
    nutrition = calculate_recipe_nutrition(recipe, index)
    assert nutrition["status"] == "calculated"
    assert nutrition["amounts"]["sodium_mg"] == pytest.approx(2200.02)  # 5.6 g x 39286 mg per 100 g


def test_nutritional_yeast_is_the_bragg_label():
    foods = [{**food, "_tokens": _tokenize(food["description"])} for food in load_addendum()]
    index = index_of(*foods)
    yeast = find_food("nutritional yeast", index).food
    assert yeast is not None
    assert yeast["fdc_id"] == "addendum:nutritional-yeast-bragg"
    recipe = recipe_with([ingredient("2 tbsp nutritional yeast", "nutritional yeast", 2, "tbsp")])
    amounts = calculate_recipe_nutrition(recipe, index)["amounts"]
    # The label's 2 Tbsp (10 g) serving.
    assert (amounts["calories_kcal"], amounts["protein_g"], amounts["sodium_mg"]) == (40, 5, 20)


def test_sambar_powder_and_puffed_amaranth_convert_by_volume():
    foods = [{**food, "_tokens": _tokenize(food["description"])} for food in load_addendum()]
    index = index_of(*foods)
    sambar = next(f for f in foods if f["fdc_id"] == "addendum:sambar-powder-mtr")
    amaranth = next(f for f in foods if f["fdc_id"] == "addendum:puffed-amaranth")
    # The 4 g label serving is 1 tsp, so 1 tbsp is 12 g; 1 cup of puffed amaranth is 34 g.
    assert convert_to_grams(1, "tbsp", sambar) == pytest.approx(12, abs=0.01)
    assert convert_to_grams(1, "cup", amaranth) == pytest.approx(34)
    recipe = recipe_with([ingredient("1 tbsp sambar powder", "sambar powder", 1, "tbsp")])
    amounts = calculate_recipe_nutrition(recipe, index)["amounts"]
    assert amounts["calories_kcal"] == pytest.approx(60, abs=0.1)


def test_plain_hemp_milk_is_tempt_original_unless_unsweetened():
    foods = [{**food, "_tokens": _tokenize(food["description"])} for food in load_addendum()]
    index = index_of(*foods, aliases=load_aliases())
    plain = find_food("hemp milk", index)
    assert plain.food is not None
    assert (plain.food["fdc_id"], plain.reason) == ("addendum:hemp-milk-original-tempt", "alias")
    unsweetened = find_food("unsweetened hemp milk", index)
    assert unsweetened.food is not None
    assert unsweetened.food["fdc_id"] == "addendum:hemp-milk-unsweetened"
    recipe = recipe_with([ingredient("1 cup hemp milk", "hemp milk", 1, "cup")])
    amounts = calculate_recipe_nutrition(recipe, index)["amounts"]
    # The label's 1 cup: 100 calories, 8 g carbohydrate.
    assert amounts["calories_kcal"] == pytest.approx(100, abs=1)
    assert amounts["carbohydrates_g"] == pytest.approx(8, abs=0.1)


def test_whole_and_ground_flax_are_their_own_labels():
    foods = [{**food, "_tokens": _tokenize(food["description"])} for food in load_addendum()]
    index = index_of(*foods, aliases=load_aliases())
    whole = recipe_with([ingredient("3 tbsp flax seeds", "flax seeds", 3, "tbsp")])
    ground = recipe_with([ingredient("2 tbsp ground flax", "ground flax", 2, "tbsp")])
    whole_amounts = calculate_recipe_nutrition(whole, index)["amounts"]
    ground_nutrition = calculate_recipe_nutrition(ground, index)
    # Each label's own serving: 3 Tbsp whole = 160 kcal; 2 Tbsp ground = 90 kcal.
    assert whole_amounts["calories_kcal"] == pytest.approx(160, abs=0.1)
    assert whole_amounts["fiber_g"] == pytest.approx(8, abs=0.01)
    assert ground_nutrition["status"] == "calculated"
    assert ground_nutrition["amounts"]["calories_kcal"] == pytest.approx(90, abs=0.1)
    assert ground_nutrition["amounts"]["sodium_mg"] is None  # not on the label


def test_curry_leaves_count_by_the_weighed_leaf():
    leaves = food("50", "Curry leaves", {"calories_kcal": 97}, {"leaf": 0.167})
    assert convert_to_grams(18, None, leaves) == pytest.approx(3.0, abs=0.01)


def test_a_negligible_food_adds_nothing_at_any_amount():
    hing = {**food("51", "Asafoetida", {"calories_kcal": 348}), "negligible": True}
    for ing in (
        ingredient("asafoetida", "asafoetida", None, None),
        ingredient("1/8 tsp asafoetida", "asafoetida", 0.125, "tsp"),
    ):
        assert check_ingredient(ing, index_of(hing)).status == "zero"


def test_a_tofu_block_is_its_weighed_package():
    tofu = food("52", "Tofu, extra firm", {"calories_kcal": 101}, {"block": 396.9})
    assert convert_to_grams(2, "block", tofu) == pytest.approx(793.8)


GOOD_ADDENDUM = """\
sea-salt:
  description: Salt, sea
  per_100g: {calories_kcal: 0, carbohydrates_g: 0, fiber_g: 0, sugar_alcohols_g: 0,
             protein_g: 0, fat_g: 0, saturated_fat_g: 0, sodium_mg: 39286}
  portions: {tsp: 5.6}
  source: a label
"""


@pytest.mark.parametrize(
    "broken, message",
    [
        ("  source: a label\n", "needs a description and a source"),
        ("sodium_mg: 39286", "has no value for sodium_mg"),
        ("{tsp: 5.6}", "isn't a positive weight"),
        ("fat_g: 0,", "isn't a number or null"),
    ],
)
def test_a_malformed_addendum_entry_is_an_error(tmp_path, broken, message):
    path = tmp_path / "addendum.yaml"
    replacement = {
        "  source: a label\n": "",
        "sodium_mg: 39286": "sodium_mg_typo: 1",
        "{tsp: 5.6}": "{tsp: 0}",
        "fat_g: 0,": "fat_g: lots,",
    }[broken]
    path.write_text(GOOD_ADDENDUM.replace(broken, replacement), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        load_addendum(path)


def test_addendum_is_added_to_a_loaded_index(tmp_path):
    good = tmp_path / "addendum.yaml"
    good.write_text(GOOD_ADDENDUM, encoding="utf-8")
    assert load_addendum(tmp_path / "missing.yaml") == []
    (food,) = load_addendum(good)
    assert (food["fdc_id"], food["portions"]) == ("addendum:sea-salt", {"tsp": 5.6})

    # A nutrient the source doesn't report is null: shown as not known.
    unreported = tmp_path / "unreported.yaml"
    unreported.write_text(GOOD_ADDENDUM.replace("saturated_fat_g: 0", "saturated_fat_g: null"))
    (food,) = load_addendum(unreported)
    assert food["per_100g"]["saturated_fat_g"] is None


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
        "foods": [{"fdc_id": "2", "description": "Honey", "per_100g": {}, "portions": {}}],
    }
    monkeypatch.setattr(calculate_nutrition, "build_nutrition_index", lambda fdc_dir: built)

    addendum = tmp_path / "addendum.yaml"
    addendum.write_text(GOOD_ADDENDUM, encoding="utf-8")

    index = load_or_build_index(tmp_path, cache, addendum_path=tmp_path / "none.yaml")

    assert [f["description"] for f in index["foods"]] == ["Honey"]
    assert '"version"' in cache.read_text(encoding="utf-8")
    # Current version: loaded, not rebuilt; the addendum is added in memory only.
    again = load_or_build_index(tmp_path, cache, addendum_path=addendum)
    assert again["foods"][0]["_tokens"] == {"honey"}
    assert again["_by_id"]["addendum:sea-salt"]["_tokens"] == {"salt", "sea"}
    assert "Salt, sea" not in cache.read_text(encoding="utf-8")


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


def test_missing_reviewed_food_files_are_an_error_not_silence(tmp_path, monkeypatch):
    aliases = tmp_path / "food_aliases.yaml"
    aliases.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(calculate_nutrition, "DEFAULT_ALIAS_PATH", aliases)
    monkeypatch.setattr(
        calculate_nutrition, "DEFAULT_ADDENDUM_PATH", tmp_path / "food_addendum.yaml"
    )

    with pytest.raises(ConfigError, match="food_addendum.yaml"):
        calculate_nutrition.require_reviewed_food_files()


def _nutrition_config(**paths):
    return {"paths": paths}


def test_a_usda_folder_without_a_cache_setting_is_an_error(tmp_path):
    config = _nutrition_config(nutritional_db_dir=str(tmp_path))

    with pytest.raises(ConfigError, match="nutrition_index_cache"):
        calculate_nutrition.nutrition_paths(config)
    with pytest.raises(ConfigError, match="nutrition_index_cache"):
        calculate_nutrition.load_configured_index(config)


def test_neither_setting_means_no_nutrition_and_a_warning(caplog):
    with caplog.at_level("WARNING"):
        assert calculate_nutrition.load_configured_index(_nutrition_config()) is None

    assert "nutritional_db_dir is not set" in caplog.text


def test_a_cache_with_no_usda_folder_is_used_when_it_exists(tmp_path, monkeypatch):
    cache = tmp_path / "nutrition_index.json"
    cache.write_text("{}", encoding="utf-8")
    seen = {}

    def fake_load(fdc_dir, cache_path):
        seen["args"] = (fdc_dir, cache_path)
        return {"foods": [1, 2, 3]}

    monkeypatch.setattr(calculate_nutrition, "require_reviewed_food_files", lambda: None)
    monkeypatch.setattr(calculate_nutrition, "load_or_build_index", fake_load)

    index = calculate_nutrition.load_configured_index(
        _nutrition_config(nutrition_index_cache=str(cache))
    )

    assert index == {"foods": [1, 2, 3]}
    assert seen["args"] == (None, cache)


def test_no_cache_file_and_no_usda_folder_means_no_nutrition_and_a_warning(tmp_path, caplog):
    config = _nutrition_config(
        nutritional_db_dir=str(tmp_path / "missing"),
        nutrition_index_cache=str(tmp_path / "nutrition_index.json"),
    )

    with caplog.at_level("WARNING"):
        assert calculate_nutrition.load_configured_index(config) is None

    assert "skipping nutrition calculation" in caplog.text
