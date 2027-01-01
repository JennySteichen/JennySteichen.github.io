from datetime import date
from xml.etree import ElementTree
from zipfile import ZipFile

from odf.opendocument import load
from odf.table import Table, TableColumn
from odf.text import H, P

from astras_recipe_app.meal_plan import (
    GroceryItem,
    ScaledIngredient,
    aggregate_groceries,
    scale_recipe,
    validate_manifest,
)
from astras_recipe_app.render_meal_plan_odt import (
    _grocery_columns,
    _grocery_text,
    _ingredient_text,
    _plural_unit,
    render_meal_plan_odt,
)
from astras_recipe_app.render_recipe_html import build_instruction_blocks


def test_render_meal_plan_includes_header_scaled_recipes_and_two_column_groceries(tmp_path):
    manifest = validate_manifest(
        {
            "duration_days": 7,
            "target_servings": 10,
            "menu": {
                "Breakfast": [
                    "Oat Bake",
                    "1/3 cup raspberries per serving",
                    "1 cup almond milk per serving",
                ],
                "Dinner": ["Lentil Cheelas (already have)", "1/4 avocado per serving"],
            },
            "recipes": ["Oat Bake"],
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
        None,
        manifest.menu_groceries,
        manifest.target_servings,
    )
    assert {item.name: item.category for item in groceries} == {
        "apple": "Produce",
        "rolled oats": "Grains & Dried Beans",
        "raspberries": "Produce",
        "almond milk": "Refrigerated & Dairy",
        "avocado": "Produce",
    }
    output = tmp_path / "20261211MealPlan.odt"

    render_meal_plan_odt(
        manifest,
        scaled,
        groceries,
        date(2026, 12, 11),
        output,
        recipe_links={"Oat Bake": "oat-bake"},
    )

    document = load(str(output))
    with ZipFile(output) as archive:
        content_xml = archive.read("content.xml").decode("utf-8")
        content = ElementTree.fromstring(content_xml)
    visible_text = " ".join(content.itertext())
    assert "7-day menu · 10 servings · Printed: December 11, 2026" in visible_text
    assert "3 1/3 cups raspberries" in visible_text
    assert "10 cups almond milk" in visible_text
    assert "3 avocados" in visible_text
    assert "Lentil Cheelas (already have)" in visible_text
    assert "Original: 8 servings | Planned: 10 servings | Scale factor: 1.25x" in visible_text
    assert "1 1/4 apple" in visible_text
    assert "Batch Prep" not in visible_text
    assert "Daily Assembly" not in visible_text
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
    assert heading_styles["3. Grocery List"] == "MealPlanPageBreakSection"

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


def test_a_note_already_in_the_name_is_not_repeated():
    def text(name, notes):
        return _ingredient_text(ScaledIngredient(name, name, 0.5, "cup", notes, None))

    assert text("chopped pecans", "chopped") == "1/2 cup chopped pecans"
    assert text("tempeh, sliced thick", "sliced, thick") == "1/2 cup tempeh, sliced thick"
    assert text("chopped pecans", "chopped, toasted") == "1/2 cup chopped pecans (toasted)"
    assert text("butter", "softened") == "1/2 cup butter (softened)"


def test_one_grocery_group_is_split_across_both_columns():
    items = [GroceryItem("Other", name, 1.0, None, False, False) for name in "abc"]

    first, second = _grocery_columns(items)

    assert first == [("Other", items[:2])]
    assert second == [("", items[2:])]  # no repeated heading


def test_grocery_lines_put_the_ingredient_first():
    def line(name, quantity, unit=None, **extra):
        return _grocery_text(
            GroceryItem(
                "Produce",
                name,
                quantity,
                unit,
                extra.get("optional", False),
                extra.get("to_taste", False),
                extra.get("details", ()),
                extra.get("package"),
            )
        )

    assert line("avocado", 5.0) == "5 avocados"
    assert (
        line("avocado", None, optional=True, to_taste=True, details=("sliced",))
        == "avocado, sliced (optional, to taste)"
    )
    assert line("pecans", 0.5, "cup", details=("chopped",)) == "1/2 cup pecans, chopped"
    assert (
        line("black beans", 2.0, package="(15 ounce) can", details=("rinsed and drained",))
        == "2 (15 ounce) cans black beans, rinsed and drained"
    )


def test_grocery_columns_keep_store_section_order():
    def items(category, count):
        return [
            GroceryItem(category, f"{category}{n}", 1.0, None, False, False) for n in range(count)
        ]

    groceries = items("Produce", 6) + items("Spices", 2) + items("Baking", 2) + items("Other", 1)

    first, second = _grocery_columns(groceries)

    assert [category for category, _ in first] == ["Produce"]
    assert [category for category, _ in second] == ["Spices", "Baking", "Other"]


def test_a_range_is_printed_with_both_ends():
    oil = ScaledIngredient("olive oil", "olive oil", 4, "tbsp", None, None, 8)

    assert _ingredient_text(oil) == "4–8 tbsp olive oil"


def test_liters_are_written_out():
    water = ScaledIngredient("water", "water", 2, "l", None, None)

    assert _ingredient_text(water) == "2 liters water"
    assert _plural_unit(1, "l") == "liter"
