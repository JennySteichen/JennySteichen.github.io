"""
Tests for section names (formatting_utils.py).

Run from recipe_project/:  python -m pytest
"""

import pytest

from astras_recipe_app.formatting_utils import SectionRules, hidden_sections, normalize_meal_type


@pytest.mark.parametrize(
    "folder, expected",
    [
        # Regression (2026-12-09 review): a trailing "s" was cut off, giving
        # "Lunche", "Maindishe" and "Breadsandstarche".
        ("Beverages", "Beverages"),
        ("Lunches", "Lunches"),
        ("MainDishes", "Main Dishes"),
        ("BreadsandStarches", "Breads and Starches"),
        ("Vegan Keto", "Vegan Keto"),
        ("Recipe Book 3", "Recipe Book 3"),
        ("chutneys", "Chutneys"),
        (" Raw ", "Raw"),
        ("Recipes", "Other"),  # top of the recipe folder
        ("", "Other"),
    ],
)
def test_normalize_meal_type(folder, expected):
    assert normalize_meal_type(folder) == expected


def test_hidden_sections_come_from_config_as_folder_names():
    config = {"sections": {"hidden": ["ToTry", "Menus", "RecipeBook"]}}
    assert hidden_sections(config) == {"To Try", "Menus", "Recipe Book"}
    assert normalize_meal_type("ToTry") in hidden_sections(config)


RULES = SectionRules.from_config(
    {
        "sections": {
            "hidden": ["ToTry", "Menus"],
            "collections": ["Collections"],
            "categories": {"Entree": "Main Dishes", "Lunch": "Lunches", "Bread": "Breads"},
        }
    }
)


@pytest.mark.parametrize(
    "folders, category, expected",
    [
        (("Desserts",), "Entree", "Desserts"),  # outside a collection: the folder decides
        (("Collections", "Recipe Book 3"), "Entree", "Main Dishes"),
        (("Collections", "Recipe Book 4", "Backups"), "entree", "Main Dishes"),
        (("Collections", "Recipe Book 3"), "Menu, Lunch, Bread", "Lunches"),  # first mapped
        (("Collections", "Recipe Book 3"), None, "Collections"),  # no category: hidden
        (("Collections", "Recipe Book 3"), "Household", "Collections"),  # not mapped
        (("Collections", "ToTry"), "Entree", "To Try"),  # a hidden folder stays hidden
        (("Menus",), None, "Menus"),
        ((), None, "Other"),
    ],
)
def test_section_for(folders, category, expected):
    # From the 2026-12-09 folder cleanup: recipe books aren't sections.
    assert RULES.section_for(folders, category) == expected


def test_collections_are_hidden_sections():
    assert RULES.hidden == {"To Try", "Menus", "Collections"}


def test_no_hidden_sections_configured():
    assert hidden_sections({}) == frozenset()
    assert hidden_sections({"sections": {"hidden": None}}) == frozenset()
