"""
Tests for ingredient line parsing (ingredient_parsing.py). Most lines are
real ones from the recipe collection that used to parse wrong.

Run from recipe_project/:  python -m pytest
"""

import pytest

from astras_recipe_app.ingredient_parsing import (
    amount_range,
    is_ingredient_debris,
    is_ingredient_heading,
    middle_amount,
    parse_ingredient_heading,
    parse_ingredient_line,
    parse_quantity,
    split_ingredient_line,
    without_range_note,
)


def parsed(line):
    result = parse_ingredient_line(line)
    return result["quantity"], result["unit"], result["name"]


@pytest.mark.parametrize(
    "line, food, size",
    [
        ("2 lb tempeh, sliced ½-inch thick", "tempeh", "sliced ½-inch thick"),
        ("36 oz paneer, cut into 1-inch cubes", "paneer", "cut into 1-inch cubes"),
        ("2 cups tomatos diced in 1/2 inch pieces", "tomato", "diced in 1/2 inch pieces"),
        ("3 bell peppers, cut into 1½-inch pieces", "bell pepper", "cut into 1½-inch pieces"),
        (
            "6 skinless chicken thighs -- cut into 1-inch pieces",
            "skinless chicken thigh",
            "cut into 1-inch pieces",
        ),
    ],
)
def test_piece_size_is_a_note_not_part_of_the_food(line, food, size):
    result = parse_ingredient_line(line)
    assert result["normalized_name"] == food
    assert size in result["notes"]


def test_pinch_is_not_a_piece_size():
    assert parse_ingredient_line("pinch salt")["normalized_name"] == "pinch salt"


# -------------------------
# Amounts
# -------------------------


@pytest.mark.parametrize(
    "line, expected",
    [
        # Mixed numbers used to parse as 1 with "1/2 tsp ginger" as the name.
        ("1 1/2 tsp ginger", (1.5, "tsp", "ginger")),
        ("1 ½ tsp salt", (1.5, "tsp", "salt")),
        ("1-1/2 cups water", (1.5, "cup", "water")),
        ("1½ cups rice", (1.5, "cup", "rice")),
        ("2 1/2 cups almond flour", (2.5, "cup", "almond flour")),
        ("1 1/4 c basmati rice", (1.25, "cup", "basmati rice")),
        ("½ cup rolled oats", (0.5, "cup", "rolled oats")),
        ("1/8 tsp cinnamon powder", (0.125, "tsp", "cinnamon powder")),
        ("1.5 cups milk", (1.5, "cup", "milk")),
        ("3 cardamom pods", (3, None, "cardamom pods")),
    ],
)
def test_amounts(line, expected):
    assert parsed(line) == expected


@pytest.mark.parametrize(
    "line, quantity, note",
    [
        ("1-2 hot green chillies", 1, "range: 1-2"),  # amount_range gives both ends
        ("3½–4 cups water", 3.5, "range: 3½–4"),
        ("2 to 3 carrots", 2, "range: 2 to 3"),
    ],
)
def test_ranges_take_the_lower_number_and_keep_the_range(line, quantity, note):
    result = parse_ingredient_line(line)
    assert result["quantity"] == quantity
    assert result["notes"] == note


@pytest.mark.parametrize(
    "token, expected",
    [
        ("1 1/2", 1.5),
        ("1-1/2", 1.5),
        ("1 ½", 1.5),
        ("½", 0.5),
        (".5", 0.5),
        ("1/0", None),
        ("x", None),
    ],
)
def test_parse_quantity(token, expected):
    assert parse_quantity(token) == expected


# -------------------------
# Units
# -------------------------


@pytest.mark.parametrize(
    "line, expected",
    [
        ("1/2c water", (0.5, "cup", "water")),  # glued to the amount
        ("4c water", (4, "cup", "water")),
        ("200g tofu", (200, "g", "tofu")),
        ("1 kg potatoes", (1, "kg", "potatoes")),
        ("250 ml coconut milk", (250, "ml", "coconut milk")),
        ("2 fl oz lemon juice", (2, "fl oz", "lemon juice")),
        ("1 quart vegetable broth", (1, "quart", "vegetable broth")),
        (
            "3 bunches fresh cilantro (corriander leaves)",
            (3, "bunch", "fresh cilantro (corriander leaves)"),
        ),
        ("1 TBSP ajwain seeds", (1, "tbsp", "ajwain seeds")),
        ("1 tsp. salt", (1, "tsp", "salt")),
        ("1 T sugar", (1, "tbsp", "sugar")),  # capital T: tablespoon
        ("1 t salt", (1, "tsp", "salt")),  # small t: teaspoon
        ("1 pinch salt", (1, "pinch", "salt")),
        ("2 cans chickpeas", (2, "can", "chickpeas")),
        ("1 jar pasta sauce", (1, "jar", "pasta sauce")),
        ("1 stick cinnamon", (1, "stick", "cinnamon")),
        ("1-inch fresh ginger", (1, "inch", "fresh ginger")),
        ("1 large egg", (1, "large", "egg")),
        ("1 small onion", (1, "small", "onion")),
    ],
)
def test_units(line, expected):
    assert parsed(line) == expected


def test_count_unit_keeps_the_food_name():
    # Used to give the name "cloves garlic", which never matched garlic.
    result = parse_ingredient_line("2 cloves garlic, minced")
    assert (result["quantity"], result["unit"]) == (2, "clove")
    assert result["name"] == "garlic, minced"


@pytest.mark.parametrize(
    "line, unit, normalized, notes",
    [
        # The clove after the food, or after a size: used to be named
        # "garlic clove" / "cloves garlic" and never match garlic.
        ("2 garlic cloves, minced", "clove", "garlic", "minced"),
        ("10 fresh garlic cloves", "clove", "garlic", "fresh"),
        ("5 small cloves garlic", "clove", "garlic", "small"),
        ("1 large clove garlic, minced", "clove", "garlic", "large, minced"),
        # Not garlic: whole cloves are the spice, and stay its name.
        ("5 whole cloves", None, "whole clove", None),
        ("2 stalks celery", "stalk", "celery", None),
        ("2 ribs celery", "stalk", "celery", None),
        ("2 blocks extra-firm tofu", "block", "extra-firm tofu", None),
    ],
)
def test_count_units_found_in_the_name(line, unit, normalized, notes):
    result = parse_ingredient_line(line)
    assert (result["unit"], result["normalized_name"], result["notes"]) == (unit, normalized, notes)


@pytest.mark.parametrize(
    "line, normalized, notes",
    [
        ("1 cup coconut oil, melted", "coconut oil", "melted"),
        ("2 tbsp butter, softened", "butter", "softened"),
        ("1 onion, finely chopped", "onion", "finely, chopped"),
        ("6 medium potatoes", "potato", None),
        ("3 tomatoes", "tomato", None),
    ],
)
def test_normalized_names(line, normalized, notes):
    result = parse_ingredient_line(line)
    assert (result["normalized_name"], result["notes"]) == (normalized, notes)


# -------------------------
# Name cleanup
# -------------------------


@pytest.mark.parametrize(
    "line, name",
    [
        ("1/2 cup of sugar", "sugar"),  # used to be "of sugar"
        ("⠀ salt to taste", "salt to taste"),  # invisible braille-blank character
        ("salt &amp; pepper to taste", "salt & pepper to taste"),
    ],
)
def test_name_cleanup(line, name):
    assert parse_ingredient_line(line)["name"] == name


def test_raw_text_is_kept_as_written():
    assert parse_ingredient_line("salt &amp; pepper")["raw_text"] == "salt &amp; pepper"


def test_encoding_error_is_noted():
    assert parse_ingredient_line("� cup flour")["notes"] == "encoding error in quantity"


# -------------------------
# Headings and debris
# -------------------------


@pytest.mark.parametrize(
    "line", ["Spices", "Optional:", "DOSA PANCAKE:", "Vegetables", "Dressing", "Marinade"]
)
def test_headings(line):
    assert is_ingredient_heading(line)


@pytest.mark.parametrize("line", ["Salt", "Black pepper", "1 cup:", "olive oil", ""])
def test_not_headings(line):
    assert not is_ingredient_heading(line)


def test_heading_entry():
    assert parse_ingredient_heading("DOSA PANCAKE:") == {
        "raw_text": "DOSA PANCAKE:",
        "name": "DOSA PANCAKE",
        "normalized_name": "dosa pancake",
        "quantity": None,
        "unit": None,
        "notes": None,
        "kind": "heading",
    }


@pytest.mark.parametrize(
    "line",
    [
        "M(cid:603)(cid:565)(cid:724) F(cid:704)(cid:603)(cid:603) K(cid:603)(cid:724)(cid:670)",
        "Elizabeth MacDowell, N.C.| http://www.meatfreeketo.com | liz@meatfreeketo.com",
        "Adapted from Cooking Light",
        "Based on recipe at http://example.com/soup",
        "* You found this recipe on 1st Traveler's Choice",
        "Recipe by Jane Doe",
        "© 2006 Extraordinary Foods",
        "6.3 8",
    ],
)
def test_debris(line):
    assert is_ingredient_debris(line)


@pytest.mark.parametrize(
    "line", ["1 cup oats", "Salt", "2 tbsp tahini (www.example.com)", "Spices"]
)
def test_not_debris(line):
    assert not is_ingredient_debris(line)


@pytest.mark.parametrize(
    "line, expected",
    [
        # A lone c is cups; capital T is tablespoons; small t is teaspoons --
        # with a period, or glued to the amount.
        ("1 c flour", (1, "cup", "flour")),
        ("1/2 c. sugar", (0.5, "cup", "sugar")),
        ("1/2c water", (0.5, "cup", "water")),
        ("1 C flour", (1, "cup", "flour")),
        ("2 T olive oil", (2, "tbsp", "olive oil")),
        ("1T oil", (1, "tbsp", "oil")),
        ("1 T. honey", (1, "tbsp", "honey")),
        ("1 t salt", (1, "tsp", "salt")),
        ("1/2t cumin", (0.5, "tsp", "cumin")),
        ("1 t. vanilla", (1, "tsp", "vanilla")),
        # Words that only start with those letters are not units.
        ("1 tea bag", (1, None, "tea bag")),
        ("1 tomato", (1, None, "tomato")),
        ("2 carrots", (2, None, "carrots")),
    ],
)
def test_single_letter_units(line, expected):
    assert parsed(line) == expected


# -------------------------
# To taste
# -------------------------


@pytest.mark.parametrize(
    "line",
    [
        "Salt to taste",
        "salt (to taste)",
        "salt &amp; pepper to taste",
        "Salt",
        "Black pepper",
        "1 pinch saffron",
        "Small pinch hing (asafoetida), optional",
        "1 dash cayenne",
        "1 Tbsp olive oil (optional)",
        "Water as needed",
        "Fresh cilantro, for garnish",
        "Cooked rice, for serving",
    ],
)
def test_to_taste(line):
    assert parse_ingredient_line(line).get("kind") == "to_taste"


@pytest.mark.parametrize(
    "line", ["1 tsp salt", "1/2 tsp black pepper", "1 red bell pepper", "2 cups water", "Garlic"]
)
def test_not_to_taste(line):
    assert "kind" not in parse_ingredient_line(line)


@pytest.mark.parametrize(
    "line, parts",
    [
        (
            "1 ½ cups flax seeds 1/3 cup sunflower seeds optional",
            ["1 ½ cups flax seeds", "1/3 cup sunflower seeds optional"],
        ),
        (
            "½ cup olive oil 1 1/4 cup basmati rice 2 Tbsp tomato paste",
            ["½ cup olive oil", "1 1/4 cup basmati rice", "2 Tbsp tomato paste"],
        ),
        ("2 cloves garlic 1 tsp salt", ["2 cloves garlic", "1 tsp salt"]),
        (
            "4 cup loki squash (about 1/2 lb) 1 tsp ginger",
            ["4 cup loki squash (about 1/2 lb)", "1 tsp ginger"],
        ),
        (
            "⠀ 1⁄4 cup hemp seeds ⠀ ½ cup hemp seeds, ~80g",
            ["1/4 cup hemp seeds", "½ cup hemp seeds, ~80g"],
        ),
    ],
)
def test_two_ingredients_on_one_line_are_split(line, parts):
    assert split_ingredient_line(line) == parts


@pytest.mark.parametrize(
    "line",
    [
        "1/2 cup plus 4 Tablespoons all-purpose flour",
        "1/4 cup fresh mint or 1/8 cup dried mint (optional)",
        "1 cup dried chickpeas OR 1 16oz can chickpeas, drained",
        "1 pkg 14 oz paneer",
        "1 15oz can refried beans",
        "1 c potatoes, cut into 1/2 inch cubes",
        "2 large leeks, white and light-green parts, about 4 cups thinly sliced",
        "2 cups / 75g firmly packed fresh baby spinach",
        "1.5c+2TBSP Rice Dream",
        "1 can coconut milk, approximately 13.5 to 14 ounces",
        "2 eggs + enough egg whites to make 1 cup",
        "1 tbsp coconut oil, plus ½ tsp for frying",
        "125 calories | 1.4g net carbs | .1g protein | 13.5g fat 422 calories | 4.9g net carbs",
        "Optional: 1 tsp vanilla or stevia for flavor",
    ],
)
def test_one_ingredient_is_not_split(line):
    assert split_ingredient_line(line) == [line]


@pytest.mark.parametrize(
    "line",
    [
        "1 ½ cups flax seeds 1/3 cup sunflower seeds optional",
        "1 bunch cilantro, washed well and chopped ½ cup celery optional",
        "Optional: 1 cup chana daal 1 oz tomato paste",
    ],
)
def test_two_ingredients_on_one_line_are_not_dropped_as_optional(line):
    parsed = parse_ingredient_line(line)
    assert "kind" not in parsed
    assert "two ingredients on one line" in parsed["notes"]


@pytest.mark.parametrize(
    "line",
    [
        "1 can (15 oz) chickpeas, optional",
        "2 tbsp chopped cilantro, for garnish",
        "1/4 cup fresh mint or 1/8 cup dried mint (optional)",
        "Optional: 1 tsp vanilla or stevia for flavor",
        "hot water--1/8 cup or more, as needed",
    ],
)
def test_an_amount_in_parentheses_is_not_a_second_ingredient(line):
    assert parse_ingredient_line(line).get("kind") == "to_taste"


def test_a_size_in_inches_is_not_a_second_ingredient():
    line = "1 cucumber, 8 inches long, peeled and roughly cut into chunks"
    assert "two ingredients" not in (parse_ingredient_line(line)["notes"] or "")


@pytest.mark.parametrize(
    "line, low, high, middle",
    [
        ("2-4 Tbsp olive oil", 2, 4, 3),
        ("3½–4 cups water", 3.5, 4, 3.75),
        ("2 to 3 carrots", 2, 3, 2.5),
        ("2 Tbsp olive oil", 2, None, 2),
        ("salt to taste", None, None, None),
    ],
)
def test_a_range_keeps_both_ends_and_counts_the_middle(line, low, high, middle):
    ingredient = parse_ingredient_line(line)

    assert amount_range(ingredient) == (low, high)
    assert middle_amount(ingredient) == middle


def test_a_range_is_read_from_the_line_even_in_an_old_or_edited_record():
    assert amount_range({"quantity": 2, "raw_text": "2-4 Tbsp oil"}) == (2, 4)
    assert amount_range({"quantity": 3, "raw_text": "2-4 Tbsp oil"}) == (3, None)  # changed
    assert amount_range({"quantity": 2, "raw_text": None}) == (2, None)


@pytest.mark.parametrize(
    "notes, kept",
    [
        ("range: 1-2", None),
        ("range: 1-2, chopped", "chopped"),
        ("chopped", "chopped"),
        (None, None),
    ],
)
def test_the_range_note_can_be_left_out(notes, kept):
    assert without_range_note(notes) == kept
