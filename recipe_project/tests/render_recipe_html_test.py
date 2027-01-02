"""
Tests for the recipe page template (shared by render_recipe_html.py and webapp.py).

Run from recipe_project/:  python -m pytest
"""

import json
from pathlib import Path

from astras_recipe_app.render_recipe_html import render_recipe_html, star_text

TEMPLATE_DIR = Path(__file__).resolve().parents[1] / "src" / "astras_recipe_app" / "templates"

RECIPE = {
    "id": "oat-bake-1",
    "title": "Oat Bake",
    "meal_type": "Breakfast",
    "servings": 4,
    "ingredients": [
        {"raw_text": "1/2 cup oats", "name": "oats", "quantity": 0.5, "unit": "cup", "notes": None}
    ],
    "instructions": ["Mix and bake."],
    "tags": ["vegetarian", "egg-free"],
    "adaptations": [
        {"tag": "egg-free", "note": "For egg-free version: use flax eggs.", "source_file": "a.odt"}
    ],
    "variations": [
        {
            "label": "Additions in b.docx",
            "source_file": "b.docx",
            "ingredients": ["1/2 cup raisins"],
        }
    ],
    "sources": [
        {"file_path": "Recipes/a.odt", "file_type": "odt"},
        {"file_path": "Recipes/b.docx", "file_type": "docx"},
    ],
}


def render(tmp_path, recipe):
    src, out = tmp_path / "recipe.json", tmp_path / "recipe.html"
    src.write_text(json.dumps(recipe), encoding="utf-8")
    render_recipe_html(src, TEMPLATE_DIR, out)
    return out.read_text(encoding="utf-8")


def test_page_shows_tags_adaptations_and_variations_but_not_source_files(tmp_path):
    html = render(tmp_path, RECIPE)

    assert "vegetarian, egg-free" in html
    assert "['vegetarian'" not in html  # not the raw Python list
    assert "For egg-free version: use flax eggs." in html
    assert "Additions in b.docx" in html
    assert "1/2 cup raisins" in html
    assert "Source files" not in html
    assert "Recipes/a.odt" not in html  # the paths stay in the recipe, not on the page


def test_the_saved_html_page_shows_a_worked_out_keto_tag(tmp_path):
    nutrition = {"status": "stated", "basis": "serving", "amounts": {"net_carbs_g": 2.0}}

    assert "vegetarian, egg-free, keto" in render(tmp_path, {**RECIPE, "nutrition": nutrition})


def test_page_without_optional_sections(tmp_path):
    plain = {k: v for k, v in RECIPE.items() if k not in ("adaptations", "variations", "sources")}
    html = render(tmp_path, {**plain, "tags": []})

    assert "Dietary adaptations" not in html
    assert "Variations" not in html
    assert "Source files" not in html


def test_instruction_notes_and_options_are_not_numbered_steps(tmp_path):
    recipe = {
        **RECIPE,
        "instructions": [
            "Mix the ingredients.",
            "Cooking Notes:",
            "Keep the pan at medium heat.",
            "Serving Suggestion: Serve with chutney.",
            "Notes:",
            "Chickpea flour keeps these together.",
            "Low Carb Option: Use Onion Bread instead of tortilla chips.",
        ],
    }

    html = render(tmp_path, recipe)

    assert "<li>Mix the ingredients.</li>" in html
    assert '<li class="instruction-note">Keep the pan at medium heat.</li>' in html
    assert '<li class="instruction-note">Serve with chutney.</li>' in html
    assert '<li class="instruction-note">Chickpea flour keeps these together.</li>' in html
    assert '<li class="instruction-note">Use Onion Bread instead of tortilla chips.</li>' in html
    assert "<li>Serve with chutney.</li>" not in html


# -------------------------
# Nutrition section
# -------------------------


def nutrition(status, basis, amounts, **extra):
    return {
        "status": status,
        "basis": basis,
        "basis_label": None,
        "servings": None,
        "amounts": amounts,
        "method": "test",
        "excluded_ingredients": [],
        "unmatched_ingredients": [],
        **extra,
    }


def text_of(html):
    """The page's words with whitespace collapsed, for phrase checks."""
    return " ".join(html.split())


def test_stated_nutrition_shows_its_serving_and_values(tmp_path):
    stated = nutrition(
        "stated",
        "serving",
        {"calories_kcal": 330.0, "fat_g": 3.0, "net_carbs_g": None},
        basis_label="2 pancakes = ½ recipe",
        stated_text=["Calories: 330g", "Net carbs: ~50–54 g"],
    )
    html = text_of(render(tmp_path, {**RECIPE, "nutrition": stated}))

    assert "Per serving (2 pancakes = ½ recipe) · serves 4" not in html  # servings: None
    assert "Per serving (2 pancakes = ½ recipe)" in html
    assert "Calories</th> <td>330</td>" in html
    assert "Fat</th> <td>3 g</td>" in html
    assert "Net carbs</th> <td>not known</td>" in html
    assert "Protein" not in html  # not stated, not shown
    assert "As given in the recipe." in html
    assert "Net carbs: ~50–54 g" in html


def test_calculated_per_serving_with_excluded_footnote(tmp_path):
    calculated = nutrition(
        "calculated",
        "serving",
        {"calories_kcal": 237.054, "sodium_mg": 4.6},
        servings=4,
        excluded_ingredients=["salt to taste"],
    )
    html = text_of(render(tmp_path, {**RECIPE, "nutrition": calculated}))

    assert "Per serving · serves 4" in html
    assert "Calories</th> <td>237.1</td>" in html
    assert "Sodium</th> <td>4.6 mg</td>" in html
    assert "Calculated from USDA FoodData Central." in html
    assert "Not included: salt to taste" in html


def test_calculated_without_servings_says_per_recipe(tmp_path):
    calculated = nutrition("calculated", "recipe", {"calories_kcal": 1200.0})
    html = text_of(render(tmp_path, {**RECIPE, "servings": None, "nutrition": calculated}))

    assert "Per recipe (the whole recipe; the number of servings isn't given)" in html


def test_stated_without_a_serving_size_says_so(tmp_path):
    stated = nutrition("stated", None, {"calories_kcal": 344.0})
    html = text_of(render(tmp_path, {**RECIPE, "nutrition": stated}))

    assert "As stated in the recipe (serving size not given)" in html


def test_unavailable_or_missing_nutrition_says_not_available(tmp_path):
    unavailable = nutrition(
        "unavailable", None, None, unmatched_ingredients=["7 cups puffed amaranth"]
    )
    for value in (unavailable, None):
        html = render(tmp_path, {**RECIPE, "nutrition": value})
        assert "Nutrition information not available." in html
        assert "Calories" not in html


def test_worked_out_net_carbs_show_without_a_note(tmp_path):
    calculated = nutrition(
        "calculated",
        "recipe",
        {"carbohydrates_g": 60.0, "fiber_g": 10.0, "sugar_alcohols_g": 0.0, "net_carbs_g": 50.0},
        derived_fields=["net_carbs_g"],
    )
    html = text_of(render(tmp_path, {**RECIPE, "nutrition": calculated}))

    assert "Net carbs</th> <td>50 g</td>" in html
    assert "Net carbs =" not in html
    assert "Sugar alcohols</th> <td>0 g</td>" in html


def test_ingredient_heading_shows_bold_without_amount(tmp_path):
    heading = {
        "raw_text": "Spices:",
        "name": "Spices",
        "normalized_name": "spices",
        "quantity": None,
        "unit": None,
        "notes": None,
        "kind": "heading",
    }
    oats = {
        "raw_text": "1/2 cup oats",
        "name": "oats",
        "quantity": 0.5,
        "unit": "cup",
        "notes": None,
    }
    html = text_of(render(tmp_path, {**RECIPE, "ingredients": [heading, oats]}))

    assert '<li class="ingredient-heading"><strong>Spices</strong></li>' in html
    assert "oats" in html


def test_the_saved_html_page_has_no_sign_in_parts(tmp_path):
    html = render(tmp_path, RECIPE)

    assert "Your rating" not in html
    assert "All recipes" not in html
    assert "Share with the family" not in html


def test_stars_show_as_filled_and_empty():
    assert star_text(3) == "\u2605\u2605\u2605\u2606\u2606"
    assert star_text(5) == "\u2605" * 5


def test_the_saved_html_page_carries_the_copyright_note(tmp_path):
    assert "protected by copyright" in render(tmp_path, RECIPE)


def test_the_saved_html_page_shows_the_source_when_there_is_one(tmp_path):
    with_source = render(tmp_path, {**RECIPE, "credit": "Simply Mushrooms by Jane Doe"})

    assert "Source: Simply Mushrooms by Jane Doe" in with_source
    assert "Source:" not in render(tmp_path, RECIPE)
