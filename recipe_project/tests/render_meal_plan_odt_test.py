from datetime import date
from xml.etree import ElementTree
from zipfile import ZipFile

from odf.opendocument import load
from odf.table import Table, TableColumn
from odf.text import H, P

from meal_plan import aggregate_groceries, scale_recipe, validate_manifest
from render_meal_plan_odt import render_meal_plan_odt
from render_recipe_html import build_instruction_blocks


def test_render_meal_plan_includes_header_scaled_recipes_notes_and_two_column_groceries(tmp_path):
    manifest = validate_manifest(
        {
            "duration_days": 7,
            "target_servings": 10,
            "menu": {"Breakfast": ["Oat Bake"], "Dinner": ["Lentil Cheelas"]},
            "recipe_ids": ["oat-bake"],
            "recipe_links": {"Oat Bake": "oat-bake"},
            "additional_groceries": [
                {
                    "name": "raspberries",
                    "quantity_per_serving": 1 / 3,
                    "unit": "cup",
                    "category": "Produce",
                },
                {
                    "name": "almond milk",
                    "quantity_per_serving": 1,
                    "unit": "cup",
                    "category": "Refrigerated",
                },
                {
                    "name": "avocado",
                    "quantity_per_serving": 0.25,
                    "unit": None,
                    "category": "Produce",
                },
            ],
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
        "instructions": [
            "Mix and bake.",
            "Cooking Notes:",
            "Keep the pan at medium heat.",
            "Serving Suggestion: Serve with chutney.",
            "Notes:",
            "Chickpea flour keeps these together.",
            "Low Carb Option: Use Onion Bread instead of tortilla chips.",
        ],
    }
    scaled = [scale_recipe(recipe, manifest.target_servings)]
    groceries = aggregate_groceries(
        scaled,
        manifest.grocery_sections,
        manifest.additional_groceries,
        manifest.target_servings,
    )
    output = tmp_path / "20261211MealPlan.odt"

    render_meal_plan_odt(manifest, scaled, groceries, date(2026, 12, 11), output)

    document = load(str(output))
    with ZipFile(output) as archive:
        content_xml = archive.read("content.xml").decode("utf-8")
        content = ElementTree.fromstring(content_xml)
    visible_text = " ".join(content.itertext())
    assert "7-day menu · 10 servings · Printed: December 11, 2026" in visible_text
    assert "3 1/3 cups raspberries" in visible_text
    assert "10 cups almond milk" in visible_text
    assert "2 1/2 avocados" in visible_text
    assert "Original: 8 servings | Planned: 10 servings | Scale factor: 1.25x" in visible_text
    assert "rounded from 1 1/4 to 1" in visible_text
    assert "Bake the muffins on Saturday." in visible_text
    assert "Warm one serving for breakfast." in visible_text
    assert "1. Mix and bake." in visible_text
    assert "2. Keep the pan at medium heat." not in visible_text
    assert "2. Serving Suggestion" not in visible_text
    assert "2. Notes" not in visible_text
    assert "2. Low Carb Option" not in visible_text
    assert "Low Carb Option" in visible_text
    assert "Cream of Vegetable Soup" not in visible_text
    assert visible_text.index("7-day menu · 10 servings") < visible_text.index("2. Recipes")
    tables = document.getElementsByType(Table)
    assert len(tables) == 1
    assert len(tables[0].getElementsByType(TableColumn)) == 2
    assert 'xlink:href="#oat-bake"' in content_xml
    assert 'text:name="oat-bake"' in content_xml
    breakfast = next(
        paragraph
        for paragraph in document.getElementsByType(P)
        if paragraph.firstChild and paragraph.firstChild.data == "Breakfast"
    )
    assert breakfast.getAttribute("stylename") == "MealPlanMealHeading"
    recipe_heading = next(
        heading
        for heading in document.getElementsByType(H)
        if heading.firstChild and heading.firstChild.data == "2. Recipes"
    )
    assert recipe_heading.getAttribute("stylename") == "MealPlanPageBreakSection"
    text_namespace = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
    heading_styles = {
        "".join(node.itertext()): node.get(f"{{{text_namespace}}}style-name")
        for node in content.iter()
        if node.tag.endswith("}h")
    }
    for text in ("3. Weekend Batch Prep", "4. Grocery List"):
        assert heading_styles[text] == "MealPlanPageBreakSection"

    namespaces = {
        "fo": "urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0",
        "style": "urn:oasis:names:tc:opendocument:xmlns:style:1.0",
    }
    with ZipFile(output) as archive:
        styles = ElementTree.fromstring(archive.read("styles.xml"))
    plan_styles = styles.findall(".//style:style", namespaces)
    styles_by_name = {style.get(f"{{{namespaces['style']}}}name"): style for style in plan_styles}
    for style in plan_styles:
        style_name = style.get(f"{{{namespaces['style']}}}name", "")
        if style_name.startswith(("MealPlan", "Grocery")):
            text_properties = style.find("style:text-properties", namespaces)
            assert text_properties is not None
            font_size = text_properties.get(f"{{{namespaces['fo']}}}font-size")
            assert font_size is not None and float(font_size[:-2]) >= 11
    section_text_properties = styles_by_name["MealPlanSection"].find(
        "style:text-properties", namespaces
    )
    recipe_text_properties = styles_by_name["MealPlanRecipe"].find(
        "style:text-properties", namespaces
    )
    assert section_text_properties is not None
    assert recipe_text_properties is not None
    assert section_text_properties.get(f"{{{namespaces['fo']}}}font-size") == "14pt"
    assert recipe_text_properties.get(f"{{{namespaces['fo']}}}font-size") == "13pt"
    for style_name, margin in (
        ("MealPlanMenuBullet", "0.55in"),
        ("MealPlanIngredientBullet", "0.5in"),
        ("MealPlanDirection", "0.5in"),
    ):
        paragraph_properties = styles_by_name[style_name].find(
            "style:paragraph-properties", namespaces
        )
        assert paragraph_properties is not None
        assert paragraph_properties.get(f"{{{namespaces['fo']}}}margin-left") == margin
    section_properties = styles_by_name["MealPlanSection"].find(
        "style:paragraph-properties", namespaces
    )
    assert section_properties is not None
    assert section_properties.get(f"{{{namespaces['fo']}}}margin-bottom") == "0.12in"
    page_break_style = styles_by_name["MealPlanPageBreakSection"]
    paragraph_properties = page_break_style.find("style:paragraph-properties", namespaces)
    assert paragraph_properties is not None
    assert paragraph_properties.get(f"{{{namespaces['fo']}}}break-before") == "page"
    assert build_instruction_blocks(
        [
            "Mix.",
            "Notes on serving temperature matter.",
            "Serving Suggestion: Serve with chutney.",
            "Notes:",
            "Keep refrigerated.",
        ]
    ) == [
        {"type": "step", "text": "Mix."},
        {"type": "step", "text": "Notes on serving temperature matter."},
        {"type": "heading", "text": "Serving Suggestion"},
        {"type": "note", "text": "Serve with chutney."},
        {"type": "heading", "text": "Notes"},
        {"type": "note", "text": "Keep refrigerated."},
    ]
