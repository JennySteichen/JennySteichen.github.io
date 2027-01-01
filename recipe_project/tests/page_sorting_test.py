"""Tests for sorting the text of a photographed page into a recipe (page_sorting.py)."""

import pytest

from astras_recipe_app.page_sorting import sort_page

PAGE = """Black Bean Burgers

Nice to make in a pinch, and good with pickles.

1(15-ounce) can black beans,
drained and rinsed
¥, cup (40g) chia seeds
l teaspoon garlic
2 tablespoons low-
sodium tamari
Lettuce leaves, for serving

OPTIONAL TOPPINGS:
Pickle slices
Sauerkraut

YIELD: 4 burgers
(1 per serving)
PREP TIME: 5 minutes
COOK TIME: 1 hour 45 minutes

« Preheat the oven to 350°F and line a
baking sheet.
« Form the mixture into 4 patties.

VARIATIONS
Replace the garlic with onion powder.

148 calories | 7.8g fat | 10.4g protein"""


def test_a_page_without_headings_is_sorted_by_what_its_lines_say():
    page = sort_page(PAGE, "Black Bean Burgers")

    assert page.title == "Black Bean Burgers"
    assert page.ingredients == [
        "1 (15-ounce) can black beans, drained and rinsed",
        "? cup (40g) chia seeds",
        "1 teaspoon garlic",
        "2 tablespoons low-sodium tamari",
        "Lettuce leaves, for serving",
        "OPTIONAL TOPPINGS:",
        "Pickle slices",
        "Sauerkraut",
    ]
    assert page.steps == [
        "Preheat the oven to 350°F and line a baking sheet.",
        "Form the mixture into 4 patties.",
    ]
    assert (page.prep_minutes, page.cook_minutes) == (5, 105)
    assert page.nutrition == ["148 calories | 7.8g fat | 10.4g protein"]
    assert page.notes[0] == "Nice to make in a pinch, and good with pickles."
    assert page.notes[-1] == "VARIATIONS Replace the garlic with onion powder."


@pytest.mark.parametrize(
    "read, kept",
    [
        ("¥, cup milk", "? cup milk"),
        ("‘cup milk", "? cup milk"),
        ("4 cup milk", "? cup milk"),  # a whole number would say cups
        ("14 cup milk", "? cup milk"),
        ("24 cups milk", "? cups milk"),  # 2½
        ("1/4 cups milk", "? cups milk"),  # 1¼
        ("7/4 cup milk", "? cup milk"),
        ("2h cups milk", "2? cups milk"),
        ("¥, medium-size onion", "? medium-size onion"),
        ("1 cup milk", "1 cup milk"),
        ("1/2 cup milk", "1/2 cup milk"),
        ("1 1/2 cup milk", "1 1/2 cup milk"),
        ("1 1/2 cups milk", "1 1/2 cups milk"),
        ("¾ cup milk", "¾ cup milk"),
        ("2-3 cups milk", "2-3 cups milk"),
        ("2.5 cups milk", "2.5 cups milk"),
        ("10 cups milk", "10 cups milk"),
        ("2 cups milk", "2 cups milk"),
    ],
)
def test_an_amount_that_was_misread_shows_as_unread_and_others_are_kept(read, kept):
    page = sort_page(f"Cocoa\n\n{read}\n2 tablespoons cocoa")

    assert page.ingredients == [kept, "2 tablespoons cocoa"]


@pytest.mark.parametrize("title", ["Variations", "1 cup of milk", "By User One", "until hot."])
def test_a_line_that_cannot_be_the_title_is_not_lost(title):
    page = sort_page(f"2 cups milk\n1 cup cream\n\n{title} and some more words", title)

    assert page.title is None
    assert title in " ".join([*page.ingredients, *page.steps, *page.notes])


def test_only_the_title_line_itself_is_removed():
    page = sort_page("Cocoa\n\nHot Cocoa\nDrink\n\n2 cups milk\nCocoa", "Hot Cocoa Drink")

    assert page.title == "Hot Cocoa Drink"
    assert page.ingredients == ["2 cups milk", "Cocoa"]


def test_an_unclosed_bracket_does_not_swallow_the_next_ingredients():
    page = sort_page("1 onion, chopped (about\n1 cup)\n2 carrots (peeled\n3 cloves garlic")

    assert page.ingredients == [
        "1 onion, chopped (about 1 cup)",
        "2 carrots (peeled",
        "3 cloves garlic",
    ]


def test_arrows_and_buttons_from_a_website_are_left_out_of_a_photo():
    page = sort_page(
        "< Back\n\nCocoa\n2 cups milk →\n½ cup cocoa\n▶ 🔖\n\n"
        "Heat the milk and cocoa to 80°C.\n\n‹ Next ›"
    )

    assert page.title == "Cocoa"
    assert page.ingredients == ["2 cups milk", "½ cup cocoa"]
    assert page.steps == ["Heat the milk and cocoa to 80°C."]
    assert not any(mark in str(page) for mark in "<>→▶🔖‹›")


def test_a_list_and_the_steps_in_one_block_are_separated():
    page = sort_page(
        "Cocoa\n2 cups milk\n1 cup cream\nStep 1\nHeat the milk\nslowly.\nStep 2\nServe."
    )

    assert page.title == "Cocoa"
    assert page.ingredients == ["2 cups milk", "1 cup cream"]
    assert page.steps == ["Heat the milk slowly.", "Serve."]


def test_headings_on_the_page_say_what_follows():
    page = sort_page("Ingredients\nMilk\nCocoa\nDirections\nWarm it all through")

    assert page.ingredients == ["Milk", "Cocoa"]
    assert page.steps == ["Warm it all through"]


def test_a_step_that_goes_on_to_the_next_page_is_joined():
    page = sort_page(
        "2 cups milk\n1 cup cream\n\n1) Heat the milk\nuntil\n\nit steams.\n\n2) Serve."
    )

    assert page.steps == ["1) Heat the milk until it steams.", "2) Serve."]


def test_the_next_steps_number_starts_a_step_even_without_its_capital():
    page = sort_page("2 cups milk\n1 cup cream\n\n3) Heat the milk.\n\n4 open the lid and serve")

    assert page.steps == ["3) Heat the milk.", "4 open the lid and serve"]


WEBSITE = """Hello and welcome back to my blog!

Easy Vegan Chili

Prep Time: 15 minutes
Servings: 6

Ingredients
▢ 1 tablespoon olive oil
▢ 2 cans (15 oz) black beans,
drained
salt
pepper
Instructions
Heat the oil.
Add the beans and simmer
for 30 minutes.
Season with salt and pepper to taste.
Notes
4 cups of water may be added for a soup.
Nutrition
Calories: 210kcal | Protein: 11g"""


def test_typed_text_is_sorted_by_its_headings_and_its_amounts_are_kept():
    page = sort_page(WEBSITE, typed=True)

    assert page.title == "Easy Vegan Chili"
    assert (page.servings, page.prep_minutes) == (6, 15)
    assert page.ingredients == [
        "1 tablespoon olive oil",
        "2 cans (15 oz) black beans, drained",
        "salt",  # a new line is a new ingredient
        "pepper",
    ]
    assert page.steps == [
        "Heat the oil.",
        "Add the beans and simmer for 30 minutes.",
        "Season with salt and pepper to taste.",
    ]
    assert page.notes == [
        "Hello and welcome back to my blog!",
        "Notes 4 cups of water may be added for a soup.",  # not "? cups"
    ]
    assert page.nutrition == ["Calories: 210kcal | Protein: 11g"]


def test_typed_steps_under_the_ingredients_heading_are_steps():
    page = sort_page("Cocoa\nIngredients\n2 cups milk\n\nHeat the milk in a pot.", typed=True)

    assert page.ingredients == ["2 cups milk"]
    assert page.steps == ["Heat the milk in a pot."]


def test_a_thousand_lines_ending_in_commas_are_sorted_quickly():
    page = sort_page("Cocoa\n" + "1 cup milk,\n" * 5000, typed=True)

    assert len(page.ingredients) > 50  # cut into pieces, not one enormous line
