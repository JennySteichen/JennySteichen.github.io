"""
Tests for the recipe page template (shared by render_recipe_html.py and webapp.py).

Run from recipe_project/:  python -m pytest
"""

import json
from pathlib import Path

from render_recipe_html import render_recipe_html

TEMPLATE_DIR = Path(__file__).resolve().parents[1] / "code"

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


def test_page_shows_tags_adaptations_variations_and_sources(tmp_path):
    html = render(tmp_path, RECIPE)

    assert "vegetarian, egg-free" in html
    assert "['vegetarian'" not in html  # not the raw Python list
    assert "For egg-free version: use flax eggs." in html
    assert "Additions in b.docx" in html
    assert "1/2 cup raisins" in html
    assert "Recipes/b.docx" in html


def test_page_without_optional_sections(tmp_path):
    plain = {k: v for k, v in RECIPE.items() if k not in ("adaptations", "variations", "sources")}
    html = render(tmp_path, {**plain, "tags": []})

    assert "Dietary adaptations" not in html
    assert "Variations" not in html
    assert "Source files" not in html
