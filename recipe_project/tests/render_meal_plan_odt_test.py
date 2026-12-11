from datetime import date
from xml.etree import ElementTree
from zipfile import ZipFile

from odf.opendocument import load
from odf.table import Table, TableColumn
from odf.text import H

from meal_plan import aggregate_groceries, scale_recipe, validate_manifest
from render_meal_plan_odt import render_meal_plan_odt


def test_render_meal_plan_includes_header_scaled_recipes_notes_and_two_column_groceries(tmp_path):
    manifest = validate_manifest(
        {
            "duration_days": 7,
            "target_servings": 10,
            "menu": {"Breakfast": ["Oat Bake"], "Dinner": ["Lentil Cheelas"]},
            "recipe_ids": ["oat-bake"],
            "batch_prep": ["Bake the muffins on Saturday."],
            "daily_assembly": ["Warm one serving for breakfast."],
            "grocery_sections": {"Produce": ["apple"]},
        }
    )
    recipe = {
        "id": "oat-bake",
        "title": "Oat Bake",
        "servings": 8,
        "ingredients": [
            {
                "name": "apple",
                "normalized_name": "apple",
                "quantity": 1,
                "unit": None,
                "notes": None,
            },
            {
                "name": "rolled oats",
                "normalized_name": "rolled oat",
                "quantity": 1.5,
                "unit": "cup",
                "notes": None,
            },
        ],
        "instructions": ["Mix and bake."],
    }
    scaled = [scale_recipe(recipe, manifest.target_servings)]
    groceries = aggregate_groceries(scaled, manifest.grocery_sections)
    output = tmp_path / "20261211MealPlan.odt"

    render_meal_plan_odt(manifest, scaled, groceries, date(2026, 12, 11), output)

    document = load(str(output))
    with ZipFile(output) as archive:
        content = ElementTree.fromstring(archive.read("content.xml"))
    visible_text = " ".join(content.itertext())
    assert "7-day menu | 10 servings" in visible_text
    assert "Printed: 2026-12-11" in visible_text
    assert "Original: 8 servings | Planned: 10 servings | Scale factor: 1.25x" in visible_text
    assert "rounded from 1 1/4 to 1" in visible_text
    assert "Bake the muffins on Saturday." in visible_text
    assert "Warm one serving for breakfast." in visible_text
    assert "1. Mix and bake." in visible_text
    assert "1. 1. Mix and bake." not in visible_text
    assert visible_text.index("7-day menu | 10 servings") < visible_text.index("2. Recipes")
    tables = document.getElementsByType(Table)
    assert len(tables) == 1
    assert len(tables[0].getElementsByType(TableColumn)) == 2
    recipe_heading = next(
        heading
        for heading in document.getElementsByType(H)
        if heading.firstChild and heading.firstChild.data == "2. Recipes"
    )
    assert recipe_heading.getAttribute("stylename") == "MealPlanPageBreak"
