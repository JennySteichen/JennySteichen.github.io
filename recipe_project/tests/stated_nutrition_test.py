"""
Tests for reading the nutrition a recipe states itself (stated_nutrition.py).
Every example line is real text from the recipe collection.

Run from recipe_project/:  python -m pytest
"""

import pytest

from astras_recipe_app.stated_nutrition import (
    find_amounts,
    is_continuation_line,
    is_nutrition_heading,
    is_nutrition_line,
    parse_stated_nutrition,
)

# -------------------------
# Headings
# -------------------------


@pytest.mark.parametrize(
    "line",
    [
        "✅ Nutrition per Serving (2 pancakes = ½ recipe)",
        "NUTRITION PER 1 SERVING",
        "NUTRITION INFORMATION: YIELD: 24 SERVING SIZE: 1 cookie",
        "Estimated Nutrition (¾ cup serving)",
        "Nutrition (2 crepes + veggies)",
        "? Nutrition Estimate (per muffin):",
        "Nutrition Facts",
        "Nutrition:",
        "Nutrition",
    ],
)
def test_nutrition_headings(line):
    assert is_nutrition_heading(line)


@pytest.mark.parametrize(
    "line",
    [
        "Nutritional yeast",
        "Nutritional yeast adds a cheesy flavor.",
        "Nutrition note",
        "Estimated daily nutrition",
        "2 tbsp nutritional yeast",
    ],
)
def test_not_nutrition_headings(line):
    assert not is_nutrition_heading(line)


# -------------------------
# Amounts
# -------------------------


@pytest.mark.parametrize(
    "line, expected",
    [
        (
            "344 calories, 29g fat, 2.5g net carbs, 17g protein",
            {"calories_kcal": 344, "fat_g": 29, "net_carbs_g": 2.5, "protein_g": 17},
        ),
        (
            "Calories: 390, Fat: 6 g, Net Carbs: 49 g, Protein: 22 g",
            {"calories_kcal": 390, "fat_g": 6, "net_carbs_g": 49, "protein_g": 22},
        ),
        (
            # Glued PDF text.
            "Amount Per Serving: CALORIES: 76TOTAL FAT: 6gCARBOHYDRATES: 2gFIBER: 4gPROTEIN: 2g",
            {
                "calories_kcal": 76,
                "fat_g": 6,
                "carbohydrates_g": 2,
                "fiber_g": 4,
                "protein_g": 2,
            },
        ),
        (
            # "33% calories from fat" is not 33 calories; mg fields stay mg.
            "Per serving: 268 Calories (kcal); 9g Total Fat; (33% calories from fat); "
            "27g Protein; 16g Carbohydrate; 3g Fiber; 80mg Cholesterol; 402mg Sodium",
            {
                "calories_kcal": 268,
                "fat_g": 9,
                "protein_g": 27,
                "carbohydrates_g": 16,
                "fiber_g": 3,
                "cholesterol_mg": 80,
                "sodium_mg": 402,
            },
        ),
        (
            # "1 Fat" in the exchange list is a food-group serving, not 1 g of fat.
            "Per Serving: 506 Calories; 12g Fat (20.6% calories from fat); 25g Protein; "
            "74g Carbohydrate; 8g Dietary Fiber; 45mg Cholesterol; 401mg Sodium. "
            "Exchanges: 4 1/2 Grain(Starch); 1 1/2 Lean Meat; 1 Fat.",
            {
                "calories_kcal": 506,
                "fat_g": 12,
                "protein_g": 25,
                "carbohydrates_g": 74,
                "fiber_g": 8,
                "cholesterol_mg": 45,
                "sodium_mg": 401,
            },
        ),
        (
            "Serving: 1eclair | Calories: 259.2kcal | Carbohydrates: 4.2g | Net Carbs: 2.3g "
            "| Protein: 4.2g | Fat: 25.8g | Saturated Fat: 14.2g",
            {
                "calories_kcal": 259.2,
                "carbohydrates_g": 4.2,
                "net_carbs_g": 2.3,
                "protein_g": 4.2,
                "fat_g": 25.8,
                "saturated_fat_g": 14.2,
            },
        ),
        ("Calories: 330g", {"calories_kcal": 330}),  # a typo for 330 calories
        ("Calories: ~170 kcal", {"calories_kcal": 170}),
        ("Sodium: 0.4 g", {"sodium_mg": 400}),
        ("Sodium: 1 g", {"sodium_mg": 1000}),
        ("Sodium: 1 gram", {"sodium_mg": 1000}),
        ("Sodium: 1 grams", {"sodium_mg": 1000}),
        ("Cholesterol: 0.2 grams", {"cholesterol_mg": 200}),
        ("Fat: 9 grams", {"fat_g": 9}),
        ("Fat: 9 g", {"fat_g": 9}),
        ("Calories 88 Total Fat 9 g", {"calories_kcal": 88, "fat_g": 9}),
    ],
)
def test_find_amounts(line, expected):
    assert find_amounts(line) == expected


@pytest.mark.parametrize(
    "line, field",
    [
        ("Net carbs: ~10–12 g", "net_carbs_g"),
        ("Calories: 55–70", "calories_kcal"),
        ("Fat: 68%", "fat_g"),
        ("Estimated 8–14 calories per 2 Tbsp", "calories_kcal"),
    ],
)
def test_ranges_and_percentages_are_not_amounts(line, field):
    assert find_amounts(line) == {field: None}


def test_two_sets_run_together_are_rejected():
    # Two-column PDF page: two recipes' nutrition on one line.
    line = (
        "313 calories | 1.2g net carbs | 5.3g protein | 31g fat "
        "239 calories | 3.4g net carbs | 8.8g protein | 21.1g fat"
    )
    assert find_amounts(line) is None
    assert not is_nutrition_line(line)


def test_a_typo_number_is_not_read():
    # "14..2g fat" is not 2 g of fat.
    amounts = find_amounts("204 calories | 5.6g net carbs | 14..2g fat are.")
    assert amounts is not None
    assert "fat_g" not in amounts


@pytest.mark.parametrize(
    "line, expected",
    [
        ("344 calories, 29g fat, 2.5g net carbs, 17g protein", True),
        ("Calories: 390, Fat: 6 g", True),
        ("Calories: 330g", False),  # one nutrient: only part of a section
        ("Breakfast: 540–615 calories | 40–45 g net carbohydrate | 17–20 g protein", False),
        ("1 cup nutritional yeast", False),
        ("2 tbsp protein powder", False),
        ("Add 1 tsp salt and 2 tbsp fat.", False),
    ],
)
def test_is_nutrition_line(line, expected):
    assert is_nutrition_line(line) is expected


@pytest.mark.parametrize(
    "line, expected",
    [("658mg Sodium", True), ("Fat: 3 g", True), ("Stir in 2 g of salt", False), ("", False)],
)
def test_is_continuation_line(line, expected):
    assert is_continuation_line(line) is expected


# -------------------------
# Records
# -------------------------


def test_section_with_serving_label_in_heading():
    record = parse_stated_nutrition(
        [
            [
                "✅ Nutrition per Serving (2 pancakes = ½ recipe)",
                "Calories: 330g",
                "Fat: 3 g",
                "Net Carbs: 54 g",
                "Protein: 17 g",
            ]
        ]
    )
    assert record is not None
    assert record["status"] == "stated"
    assert record["basis"] == "serving"
    assert record["basis_label"] == "2 pancakes = ½ recipe"
    assert record["amounts"] == {
        "calories_kcal": 330,
        "net_carbs_g": 54,
        "protein_g": 17,
        "fat_g": 3,
    }
    assert record["stated_text"][1] == "Calories: 330g"


def test_yield_and_serving_size_from_heading():
    record = parse_stated_nutrition(
        [
            [
                "NUTRITION INFORMATION: YIELD: 24 SERVING SIZE: 1 cookie",
                "Amount Per Serving: CALORIES: 76TOTAL FAT: 6gCARBOHYDRATES: 2g",
            ]
        ]
    )
    assert record is not None
    assert (record["basis"], record["basis_label"], record["servings"]) == (
        "serving",
        "1 cookie",
        24,
    )


@pytest.mark.parametrize(
    "heading, label",
    [
        ("? Nutrition Estimate (per muffin):", "1 muffin"),
        ("NUTRITION PER 1 SERVING", None),
        ("Estimated nutrition per slice", "1 slice"),
        ("Serving: 1eclair", "1 eclair"),
    ],
)
def test_serving_labels(heading, label):
    record = parse_stated_nutrition([[heading, "Calories: 110"]])
    assert record is not None
    assert (record["basis"], record["basis_label"]) == ("serving", label)


def test_nutrition_after_per_serving_colon_is_not_a_label():
    lines = [
        "Serves 8-10. Per serving: 355 calories, 11 g protein, 61 g carbohydrate, "
        "8 g fat (1 g saturated), 0 cholesterol, 80 mg sodium, 6 g fiber."
    ]
    record = parse_stated_nutrition([lines])
    assert record is not None
    assert (record["basis"], record["basis_label"]) == ("serving", None)
    assert record["amounts"]["calories_kcal"] == 355


def test_units_in_parentheses_label_format():
    lines = [
        "Nutritional Information",
        "CALORIES 997",
        "TOTAL FAT (g) 33",
        "Saturated Fat (g) 4",
        "SODIUM (mg) 1307",
        "TOTAL CARBOHYDRATE (g) 106",
        "Dietary Fiber (g) 18",
        "PROTEIN (g) 75",
    ]
    record = parse_stated_nutrition([lines])
    assert record is not None
    assert (record["basis"], record["basis_label"]) == (None, None)
    amounts = record["amounts"]
    assert (amounts["fat_g"], amounts["sodium_mg"], amounts["carbohydrates_g"]) == (33, 1307, 106)
    assert (amounts["fiber_g"], amounts["protein_g"], amounts["saturated_fat_g"]) == (18, 75, 4)


def test_per_recipe_basis():
    record = parse_stated_nutrition([["Nutrition per recipe", "Calories: 1200, Protein: 40 g"]])
    assert record is not None
    assert record["basis"] == "recipe"


def test_unlabeled_line_uses_recipe_servings_or_says_nothing():
    line = ["344 calories, 29g fat, 2.5g net carbs, 17g protein"]
    unlabeled = parse_stated_nutrition([line])
    with_servings = parse_stated_nutrition([line], recipe_servings=4)
    assert unlabeled is not None and with_servings is not None
    assert (unlabeled["basis"], unlabeled["servings"]) == (None, None)
    assert (with_servings["basis"], with_servings["servings"]) == ("serving", 4)


def test_wrapped_line_and_range_stay_in_text():
    record = parse_stated_nutrition(
        [
            [
                "Per serving: 88 Calories (kcal); 4g Total Fat; 5g Protein;",
                "658mg Sodium",
            ],
        ]
    )
    assert record is not None
    assert record["amounts"]["sodium_mg"] == 658

    ranged = parse_stated_nutrition(
        [["Estimated Nutrition", "Calories: ~170 kcal", "Net carbs: ~10–12 g"]]
    )
    assert ranged is not None
    assert ranged["amounts"] == {"calories_kcal": 170, "net_carbs_g": None}
    assert "Net carbs: ~10–12 g" in ranged["stated_text"]


def test_different_sets_in_one_recipe_give_nothing():
    # Several recipes run together in one file, each with its own nutrition line.
    sets = [
        ["481 calories | 5.9g net carbs | 16.6g protein | 40.1g fat"],
        ["466 calories | 5g net carbs | 13.8g protein | 38.9g fat"],
    ]
    assert parse_stated_nutrition(sets) is None


def test_same_set_twice_is_fine():
    line = ["Calories: 390, Fat: 6 g, Net Carbs: 49 g, Protein: 22 g"]
    record = parse_stated_nutrition([line, line])
    assert record is not None
    assert record["amounts"]["calories_kcal"] == 390


@pytest.mark.parametrize(
    "sets",
    [
        [],
        [["Nutrition note", "This plan emphasizes vegetables."]],
        [["Nutrition", "Fat: 68%"]],
        [["Nutrition", "Protein: 17 g"]],  # one macro alone isn't enough to show
        [["Nutrition", "313 calories | 31g fat 239 calories | 21.1g fat"]],
    ],
)
def test_nothing_usable(sets):
    assert parse_stated_nutrition(sets) is None


# -------------------------
# Kept nutrients and net carbs
# -------------------------


def test_sugar_and_cholesterol_are_read_but_not_kept():
    record = parse_stated_nutrition(
        [["Per serving: 268 Calories; 80mg Cholesterol; 402mg Sodium; 5g Sugar"]]
    )
    assert record is not None
    assert record["amounts"] == {"calories_kcal": 268, "sodium_mg": 402}


def test_sugar_alcohols_are_not_sugar():
    assert find_amounts("Sugar Alcohols: 4g, Sugar: 1g") == {
        "sugar_alcohols_g": 4,
        "sugar_g": 1,
    }


def test_net_carbs_worked_out_when_no_sweetener_with_sugar_alcohols():
    record = parse_stated_nutrition(
        [["Calories: 200, Carbohydrates: 20 g, Fiber: 6 g"]], recipe_text="1 cup oats"
    )
    assert record is not None
    assert record["amounts"]["net_carbs_g"] == 14
    assert record["derived_fields"] == ["net_carbs_g"]


def test_net_carbs_subtract_stated_sugar_alcohols():
    record = parse_stated_nutrition(
        [["Calories: 90, Carbs: 12 g, Fiber: 3 g, Sugar alcohols: 6 g"]],
        recipe_text="1/2 cup erythritol",
    )
    assert record is not None
    assert record["amounts"]["net_carbs_g"] == 3


@pytest.mark.parametrize(
    "recipe_text",
    ["1/2 cup erythritol", "Sweeten with Swerve to taste.", "1/4 cup monk fruit blend"],
)
def test_no_net_carbs_guess_when_a_sugar_alcohol_sweetener_is_used(recipe_text):
    record = parse_stated_nutrition(
        [["Calories: 90, Carbs: 12 g, Fiber: 3 g"]], recipe_text=recipe_text
    )
    assert record is not None
    assert "net_carbs_g" not in record["amounts"]
    assert record["derived_fields"] == []


def test_stated_net_carbs_are_never_replaced():
    record = parse_stated_nutrition([["Carbs: 12 g, Fiber: 3 g, Net Carbs: 5 g"]])
    assert record is not None
    assert record["amounts"]["net_carbs_g"] == 5
    assert record["derived_fields"] == []


def test_no_net_carbs_without_plain_carbs_and_fiber():
    record = parse_stated_nutrition([["Calories: 90, Carbs: 12 g, Fiber: 2–3 g"]])
    assert record is not None
    assert "net_carbs_g" not in record["amounts"]
