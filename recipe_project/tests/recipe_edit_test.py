"""Tests for editing a recipe from the web form (recipe_edit.py)."""

from pathlib import Path

import pytest

from astras_recipe_app.recipe_edit import (
    FIELDS,
    NUTRITION_FORM_FIELDS,
    apply_edit,
    new_recipe,
    parse_form,
    recipe_to_form,
    title_problem,
    warnings_for,
)
from astras_recipe_app.recipe_ingest import compute_content_hash, parse_recipe_block
from astras_recipe_app.schema_validator import validate_recipe

OATS = ["1/2 cup oats", "1 Tbsp honey", "2 cups water"]
STEPS = ["1) Mix the oats and honey.", "2) Add the water and bake for 20 minutes."]

CALCULATED = {
    "status": "calculated",
    "basis": "serving",
    "basis_label": None,
    "servings": 4,
    "amounts": {"calories_kcal": 200},
    "method": "usda",
    "excluded_ingredients": [],
    "unmatched_ingredients": [],
}


def stored_recipe(nutrition=None, servings=4):
    block = ["Oat Bake", "Ingredients", *OATS, "Instructions", *STEPS]
    recipe = parse_recipe_block(block, "Breakfast", Path("a.txt"), "a.txt", None)
    recipe.update(id="oat-bake-1", contributor="User 1", servings=servings, nutrition=nutrition)
    recipe["content_hash"] = compute_content_hash(recipe)
    assert validate_recipe(recipe) == []
    return recipe


def typed(**changes):
    """The form text for the stored recipe, with some fields changed."""
    return {**recipe_to_form(stored_recipe()), **changes}


# -------------------------
# The recipe as form text, and back
# -------------------------


def test_the_form_shows_the_recipe_as_text():
    form = recipe_to_form(stored_recipe())

    assert set(form) == {*FIELDS, *NUTRITION_FORM_FIELDS}
    assert form["title"] == "Oat Bake"
    assert form["servings"] == "4"
    assert form["ingredients"].splitlines() == OATS
    assert form["instructions"].splitlines() == STEPS
    assert form["prep_minutes"] == form["cook_minutes"] == form["notes"] == ""


def test_text_read_back_gives_the_same_recipe_content():
    recipe = stored_recipe()

    cleaned, errors = parse_form(recipe_to_form(recipe))

    assert errors == {}
    assert cleaned["ingredients"] == recipe["ingredients"]
    assert cleaned["instructions"] == recipe["instructions"]
    assert cleaned["servings"] == 4
    assert apply_edit(recipe, cleaned)["content_hash"] == recipe["content_hash"]


def test_a_group_heading_survives_the_round_trip():
    cleaned, _ = parse_form(typed(ingredients="Sauce:\n1 cup tomatoes"))

    assert cleaned["ingredients"][0]["kind"] == "heading"
    again = recipe_to_form({**stored_recipe(), "ingredients": cleaned["ingredients"]})
    assert again["ingredients"].splitlines()[0] == "Sauce:"


def test_servings_and_times_are_numbers_and_may_be_blank():
    cleaned, errors = parse_form(typed(servings="4.5", prep_minutes="10", cook_minutes=""))

    assert errors == {}
    assert cleaned["servings"] == 4.5
    assert cleaned["time"] == {"prep_minutes": 10.0, "cook_minutes": None}
    assert parse_form(typed(servings=""))[0]["servings"] is None


def test_tags_are_trimmed_lowercased_and_not_repeated():
    cleaned, _ = parse_form(typed(tags=" Vegetarian, quick ,, vegetarian "))

    assert cleaned["tags"] == ["vegetarian", "quick"]


# -------------------------
# Errors stop a save
# -------------------------


def test_a_recipe_needs_a_title():
    _, errors = parse_form(typed(title="   "))

    assert list(errors) == ["title"]


@pytest.mark.parametrize("text", ["", "   \n  ", "Sauce:\nSpices:"])
def test_a_recipe_needs_at_least_one_ingredient_not_just_headings(text):
    _, errors = parse_form(typed(ingredients=text))

    assert list(errors) == ["ingredients"]


@pytest.mark.parametrize(
    "field, text",
    [
        ("servings", "four"),
        ("servings", "-2"),
        ("servings", "0"),
        ("servings", "nan"),
        ("prep_minutes", "soon"),
        ("cook_minutes", "-5"),
    ],
)
def test_a_servings_or_time_that_is_not_a_sensible_number_is_an_error(field, text):
    _, errors = parse_form(typed(**{field: text}))

    assert list(errors) == [field]


def test_every_problem_is_reported_together():
    _, errors = parse_form(typed(title="", ingredients="", servings="x"))

    assert set(errors) == {"title", "ingredients", "servings"}


# -------------------------
# Warnings never stop a save
# -------------------------


def test_a_complete_recipe_has_no_warnings():
    cleaned, _ = parse_form(typed())

    assert warnings_for(cleaned) == {}


def test_missing_steps_are_warned_about():
    cleaned, errors = parse_form(typed(instructions=""))

    assert errors == {}
    assert set(warnings_for(cleaned)) == {"instructions"}


@pytest.mark.parametrize(
    "line, warned",
    [
        ("? cup milk", True),
        ("1? cups milk", True),
        ("1 can tomatoes (about ? cup)", True),
        ("1 cup milk", False),
        ("salt, or tamari?", False),
    ],
)
def test_amounts_that_could_not_be_read_from_a_photo_are_warned_about(line, warned):
    cleaned, _ = parse_form(typed(ingredients=line))

    assert ("ingredients" in warnings_for(cleaned)) == warned


def test_a_rough_idea_with_no_amounts_or_servings_is_a_complete_recipe():
    idea = typed(
        servings="", ingredients="mushrooms\nliquid aminos or tamari", instructions="Soak."
    )

    cleaned, errors = parse_form(idea)

    assert errors == {}
    assert warnings_for(cleaned) == {}
    assert cleaned["servings"] is None
    assert [i["quantity"] for i in cleaned["ingredients"]] == [None, None]
    assert apply_edit(stored_recipe(), cleaned)["servings"] is None


@pytest.mark.parametrize(
    "title",
    [
        "Main Dishes:",
        "M(cid:603)(cid:565) Free",
        "12 - 15",
        "Page 4",
        "chapter",
        "x" * 90,
    ],
)
def test_a_title_that_looks_like_junk_is_warned_about(title):
    assert title_problem(title) is not None
    cleaned, _ = parse_form(typed(title=title))
    assert "title" in warnings_for(cleaned)


@pytest.mark.parametrize(
    "title", ["Oat Bake", "Chapter House Granola Bars", "Kitchiri (Lentil Stew)"]
)
def test_a_normal_title_has_no_problem(title):
    assert title_problem(title) is None


# -------------------------
# Building the edited recipe
# -------------------------


def test_an_edit_changes_the_fields_and_keeps_everything_else():
    recipe = {**stored_recipe(), "sources": [{"file_path": "a.txt", "file_type": "txt"}]}
    cleaned, _ = parse_form(
        typed(
            title="Best Oat Bake",
            servings="6",
            tags="vegetarian",
            ingredients="1 cup oats",
            instructions="Bake it.",
            notes="Use less honey.",
        )
    )

    edited = apply_edit(recipe, cleaned)

    assert (edited["title"], edited["servings"], edited["tags"]) == (
        "Best Oat Bake",
        6,
        ["vegetarian"],
    )
    assert edited["instructions"] == ["Bake it."]
    assert edited["notes"] == "Use less honey."
    assert (edited["id"], edited["contributor"], edited["sources"]) == (
        "oat-bake-1",
        "User 1",
        recipe["sources"],
    )
    assert edited["content_hash"] == compute_content_hash(edited) != recipe["content_hash"]
    assert validate_recipe(edited) == []
    assert recipe["title"] == "Oat Bake"  # the original is not changed


def test_a_recipe_without_notes_stays_without_the_field_until_some_are_written():
    recipe = stored_recipe()

    plain = apply_edit(recipe, parse_form(typed())[0])
    noted = apply_edit(recipe, parse_form(typed(notes="Less salt."))[0])
    cleared = apply_edit(noted, parse_form(typed(notes=""))[0])

    assert "notes" not in plain
    assert noted["notes"] == "Less salt."
    assert cleared["notes"] is None


def test_calculated_nutrition_is_kept_only_while_what_it_came_from_is_unchanged():
    assert nutrition_after(CALCULATED, title="Better Name", tags="x") == CALCULATED
    assert nutrition_after(CALCULATED, ingredients="9 cups oats") is None
    assert nutrition_after(CALCULATED, servings="8") is None


def test_nutrition_the_recipe_states_is_always_kept():
    stated = {**CALCULATED, "status": "stated"}

    assert nutrition_after(stated, ingredients="9 cups oats", servings="8") == stated


def test_a_form_without_nutrition_fields_leaves_the_nutrition_alone():
    recipe = stored_recipe(nutrition=CALCULATED)
    form = {name: recipe_to_form(recipe)[name] for name in FIELDS}  # as a merge sends

    assert apply_edit(recipe, parse_form(form)[0])["nutrition"] == CALCULATED


def nutrition_after(old, **changes):
    """The nutrition after an edit that typed these form fields over the old recipe's."""
    recipe = stored_recipe(nutrition=old)
    cleaned, errors = parse_form({**recipe_to_form(recipe), **changes})
    assert errors == {}
    return apply_edit(recipe, cleaned)["nutrition"]


def test_typed_nutrition_is_saved_with_net_carbs_worked_out():
    nutrition = nutrition_after(
        None, nutrition_calories_kcal="210", nutrition_carbohydrates_g="30", nutrition_fiber_g="4.5"
    )

    assert nutrition["status"] == "entered"
    assert nutrition["basis"] == "serving"
    assert nutrition["servings"] == 4
    assert nutrition["amounts"] == {
        "calories_kcal": 210,
        "carbohydrates_g": 30,
        "fiber_g": 4.5,
        "net_carbs_g": 25.5,
    }
    again = nutrition_after(nutrition, nutrition_fiber_g="10")
    assert again["amounts"]["net_carbs_g"] == 20  # follows the numbers it came from


def test_typed_net_carbs_are_kept_as_typed():
    nutrition = nutrition_after(
        None, nutrition_carbohydrates_g="30", nutrition_fiber_g="5", nutrition_net_carbs_g="12"
    )

    assert nutrition["amounts"]["net_carbs_g"] == 12
    assert nutrition["derived_fields"] == []


def test_typed_nutrition_replaces_calculated_and_survives_new_ingredients():
    entered = nutrition_after(CALCULATED, nutrition_calories_kcal="250", ingredients="2 cups oats")
    later = nutrition_after(entered, ingredients="3 cups oats")

    assert entered["amounts"] == {"calories_kcal": 250}
    assert later == entered


def test_unchanged_numbers_keep_the_record_exactly_though_the_form_rounds_them():
    exact = {**CALCULATED, "amounts": {"calories_kcal": 200.37, "sodium_mg": None}}

    assert recipe_to_form(stored_recipe(nutrition=exact))["nutrition_calories_kcal"] == "200.4"
    assert nutrition_after(exact, title="New name") == exact


def test_correcting_stated_nutrition_keeps_the_recipes_own_wording():
    stated = {**CALCULATED, "status": "stated", "stated_text": ["Calories: 200"]}

    corrected = nutrition_after(stated, nutrition_calories_kcal="220")

    assert corrected["status"] == "entered"
    assert corrected["stated_text"] == ["Calories: 200"]


def test_clearing_every_amount_removes_the_nutrition():
    assert nutrition_after(CALCULATED, nutrition_calories_kcal="") is None


@pytest.mark.parametrize("text", ["lots", "-1", "inf", "nan", "1e999"])
def test_a_nutrition_amount_that_is_not_a_number_is_an_error(text):
    _, errors = parse_form(typed(nutrition_protein_g=text))

    assert "should be a number" in errors["nutrition"]


def test_a_recipe_with_no_nutrition_stays_that_way():
    edited = apply_edit(stored_recipe(), parse_form(typed(ingredients="9 cups oats"))[0])

    assert edited["nutrition"] is None


def test_an_edit_that_breaks_the_schema_is_refused():
    cleaned, _ = parse_form(typed())
    cleaned["servings"] = "lots"  # the form code never makes this

    with pytest.raises(ValueError, match="invalid"):
        apply_edit(stored_recipe(), cleaned)


# -------------------------
# The source (credit)
# -------------------------


def test_the_source_is_cleaned_and_optional():
    cleaned, _ = parse_form(typed(credit="  Simply   Mushrooms by\nJane Doe "))

    assert cleaned["credit"] == "Simply Mushrooms by Jane Doe"
    assert parse_form(typed(credit="   "))[0]["credit"] is None
    assert recipe_to_form(stored_recipe())["credit"] == ""


def test_a_source_that_is_a_whole_paragraph_is_refused():
    _, errors = parse_form(typed(credit="x" * 301))

    assert list(errors) == ["credit"]
    assert parse_form(typed(credit="x" * 300))[1] == {}


def test_a_source_can_be_added_changed_and_removed():
    recipe = stored_recipe()

    added = apply_edit(recipe, parse_form(typed(credit="Simply Mushrooms by Jane Doe"))[0])
    changed = apply_edit(added, parse_form(typed(credit="The Mushroom Book by Sam Roe"))[0])
    removed = apply_edit(changed, parse_form(typed(credit=""))[0])

    assert "credit" not in apply_edit(recipe, parse_form(typed())[0])
    assert added["credit"] == "Simply Mushrooms by Jane Doe"
    assert recipe_to_form(changed)["credit"] == "The Mushroom Book by Sam Roe"
    assert removed["credit"] is None
    assert validate_recipe(removed) == []
    assert removed["content_hash"] == recipe["content_hash"]  # the source is not the content


def test_the_category_changes_to_the_picked_one_and_blank_keeps_it():
    old = stored_recipe()
    assert recipe_to_form(old)["meal_type"] == "Breakfast"

    picked, _ = parse_form(typed(meal_type="Main Dishes"))
    assert apply_edit(old, picked)["meal_type"] == "Main Dishes"

    blank, _ = parse_form(typed(meal_type=""))
    assert apply_edit(old, blank)["meal_type"] == "Breakfast"


def test_a_new_recipe_is_complete_and_credited_to_the_person_who_typed_it():
    cleaned, errors = parse_form(
        {"title": "Lentil Soup", "meal_type": "Lunches", "ingredients": "1 cup lentils"}
    )

    recipe = new_recipe(cleaned, "User 2")

    assert errors == {}
    assert validate_recipe(recipe) == []
    assert recipe["id"].startswith("lentil-soup-")
    assert (recipe["contributor"], recipe["meal_type"]) == ("User 2", "Lunches")
    assert recipe["nutrition"] is None
    assert new_recipe(cleaned, "User 2")["id"] != recipe["id"]
