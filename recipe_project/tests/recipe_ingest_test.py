"""
Tests for recipe text splitting and servings parsing in recipe_ingest.py.

Run from recipe_project/:  python -m pytest
"""

import json
import zipfile
from pathlib import Path

import pytest
from docx import Document
from docx.oxml import OxmlElement
from odf.opendocument import OpenDocumentText
from odf.text import H, P

from astras_recipe_app import recipe_ingest
from astras_recipe_app.recipe_ingest import (
    clean_lines,
    clean_title,
    detect_section_headers,
    is_source_candidate,
    parse_recipe_block,
    parse_servings,
    parse_source_file,
    process_recipe_dir,
    read_docx,
    read_odt,
    record_written_recipe,
    split_into_recipes,
)
from astras_recipe_app.schema_validator import validate_recipe

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "format_tests"


# -------------------------
# parse_servings
# -------------------------


@pytest.mark.parametrize(
    "line, expected",
    [
        ("Serves 4", 4),
        ("Servings: 6", 6),
        ("SERVES 2", 2),
        ("Makes 8 servings", 8),
        ("Yield: 4 servings", 4),
        ("4 servings", 4),
        ("Makes about 6 portions", 6),
        ("Serves 4-6", 4),  # range -> lower number (conservative)
        ("Serves 4 to 6", 4),
    ],
)
def test_parse_servings_recognized(line, expected):
    assert parse_servings(line) == expected


@pytest.mark.parametrize(
    "line",
    [
        "Makes 12 cookies",  # ambiguous: cookies aren't necessarily servings
        "Serving suggestion: rice",
        "Serving size: 1 cup",
        "Servings 0",
        "Instructions",
        "1 cup lentils",
    ],
)
def test_parse_servings_not_a_servings_line(line):
    assert parse_servings(line) is None


# -------------------------
# split_into_recipes
# -------------------------


def test_instructions_header_is_not_a_new_recipe():
    # Regression: "Instructions" used to be taken as a new recipe title,
    # cutting off the real recipe's instructions (Plan_Log 2026-08-22).
    lines = ["Test Soup", "Ingredients", "1 cup lentils", "Instructions", "Boil it."]
    assert split_into_recipes(lines) == [lines]


def test_title_case_ingredient_does_not_split():
    lines = [
        "Test Soup",
        "Ingredients",
        "Salt And Pepper",
        "1 cup lentils",
        "Instructions",
        "Boil it.",
    ]
    assert split_into_recipes(lines) == [lines]


def test_one_word_instruction_does_not_split():
    lines = ["Roast Veg", "Ingredients", "2 carrots", "Directions", "Roast"]
    assert split_into_recipes(lines) == [lines]


def test_servings_line_is_not_a_title():
    lines = ["Test Soup", "Ingredients", "x", "Instructions", "Boil it.", "Serves 4"]
    assert split_into_recipes(lines) == [lines]


def test_two_recipes_in_one_file_are_split():
    first = ["Recipe One", "Ingredients", "1 cup oats", "Instructions", "Mix well."]
    second = ["Recipe Two", "Ingredients", "2 carrots", "Method", "Roast them."]
    assert split_into_recipes(first + second) == [first, second]


def test_recipe_title_with_lowercase_particle_starts_a_new_recipe(tmp_path):
    instructions = [
        "Tortilla Soup",
        "Ingredients",
        "1 onion",
        "Instructions",
        "Simmer the soup.",
        "Low Carb Option: Replace corn with chopped vegetables.",
    ]
    next_recipe = [
        "Cream of Vegetable Soup",
        "1 1/2 cups vegetable broth",
        "1/2 cup chopped onions",
    ]
    source = tmp_path / "Low Carb Recipes.txt"
    source.write_text("\n".join(instructions + next_recipe), encoding="utf-8")

    recipes = parse_source_file(source)

    soup = next(recipe for recipe in recipes if recipe["title"] == "Tortilla Soup")
    assert soup["instructions"] == [
        "Simmer the soup.",
        "Low Carb Option: Replace corn with chopped vegetables.",
    ]
    assert all("Cream of Vegetable Soup" not in line for line in soup["instructions"])


def test_labeled_title_always_starts_a_recipe():
    # Regression: recipe-program exports ("Title: X / Category: Y / ---") lost
    # titles that weren't fully Title Case -- the "Title:" line was swallowed
    # by the previous recipe and "Category: Entree" became the title.
    first = ["Title: Almond Milk", "Category: Breakfast", "---", "Ingredients", "1 c almonds"]
    second = ["Title: Chana masala", "Category: Entree", "---", "Ingredients", "1 c chickpeas"]
    third = ["RECIPE: Mush", "Ingredients", "Cream of Buckwheat"]
    assert split_into_recipes(first + second + third) == [first, second, third]


def test_preparation_label_after_separator_does_not_split():
    # Regression (recipes.txt exports): "---" after the Instructions header
    # counted as an instruction, so "Early Preparation:" became a new recipe.
    lines = [
        "Title: Kitchiri",
        "---",
        "Ingredients",
        "---",
        "1 cup lentils",
        "---",
        "Instructions",
        "---",
        "Early Preparation:",
        "1. Soak the lentils.",
        "Main Preparation:",
        "2. Cook the rice.",
    ]
    assert split_into_recipes(lines) == [lines]


def test_preamble_before_labeled_title_joins_that_recipe():
    # Regression (Gingerbreadmen.odt): "SOURCE: ..." above "RECIPE: ..." was
    # emitted as a one-line recipe of its own.
    lines = ["SOURCE: adapted from Gluten-free Gourmet", "RECIPE: Gingerbread", "INGREDIENTS:", "x"]
    assert split_into_recipes(lines) == [
        ["RECIPE: Gingerbread", "SOURCE: adapted from Gluten-free Gourmet", "INGREDIENTS:", "x"]
    ]


@pytest.mark.parametrize(
    "line",
    [
        "---",
        "Category: Entree",
        "Cuisine: Raw, Gluten-Free",
        "Page 6",
        "Before Dinner:",
        # A PDF page header, title case once lowercase "of" is allowed.
        "The Art of Flavor July 10, 2007 Page 38 of 47",
        # Two sentences run together.
        "Sample Chocolates in Springfield and Shelbyville. She",
    ],
)
def test_separator_and_metadata_lines_are_not_titles(line):
    # Regression: "---".title() == "---", so separators started fake recipes.
    lines = ["Test Soup", "Ingredients", "1 cup lentils", "Instructions", "Boil it.", line]
    assert split_into_recipes(lines) == [lines]


@pytest.mark.parametrize(
    "line, expected",
    [
        ("Title: Almond Milk", "Almond Milk"),
        ("RECIPE: Mush", "Mush"),
        ("recipe:Holiday Rice", "Holiday Rice"),
        ("Sprouted Mung Lentils2006-03-28T00:00:00Source: Pat Example", "Sprouted Mung Lentils"),
        ("Kitchiri2006-04-09T00:00:00Based on recipe in a book", "Kitchiri"),
        ("Almond Milk", "Almond Milk"),
    ],
)
def test_clean_title_removes_label(line, expected):
    assert clean_title(line) == expected


@pytest.mark.parametrize(
    "line, expected",
    [
        ("Flatbread Crust Recipe", "Flatbread Crust"),
        ("Pregnancy Belly Balm Recipe (Printable)", "Pregnancy Belly Balm Recipe (Printable)"),
        ("KETO CHOCOLATE ECLAIRS WITH LOW CARB", "Keto Chocolate Eclairs with Low Carb"),
        ("PALAK TOFU", "Palak Tofu"),
        ("Low-fat granola", "Low-fat granola"),  # not all capitals: left alone
        ("okra", "Okra"),
        ("http://example.com/8945/natural-ginger-ale/", "Natural Ginger Ale"),
        (
            "Keto Christmas Crinkle Cookies - Example Blog https://example.com/171/print",
            "Keto Christmas Crinkle Cookies",
        ),
    ],
)
def test_clean_title_tidies_names(line, expected):
    # From the 2026-12-09 review of the recipe list.
    assert clean_title(line) == expected


def test_clean_lines_drops_byte_order_mark():
    assert clean_lines("﻿Kitchiri\nIngredients\n") == ["Kitchiri", "Ingredients"]


# -------------------------
# read_odt
# -------------------------


def test_read_odt_keeps_heading_title_in_order(tmp_path):
    # Regression: only paragraphs were read, so a title styled as a heading was
    # lost and the description line became the title.
    doc = OpenDocumentText()
    doc.text.addElement(H(outlinelevel=1, text="Almond Milk"))
    doc.text.addElement(P(text="A frothy beverage that goes great with warm cereal."))
    doc.text.addElement(P(text="INGREDIENTS:"))
    doc.text.addElement(P(text="1 c whole almonds"))
    path = tmp_path / "AlmondMilk.odt"
    doc.save(str(path))

    assert clean_lines(read_odt(path)) == [
        "Almond Milk",
        "A frothy beverage that goes great with warm cereal.",
        "INGREDIENTS:",
        "1 c whole almonds",
    ]


# -------------------------
# parse_recipe_block
# -------------------------


def _parse(block):
    return parse_recipe_block(
        block, "Soups", Path("soup.txt"), "/abs/soup.txt", nutrition_index=None
    )


def test_servings_parsed_and_not_treated_as_content():
    recipe = _parse(
        ["Test Soup", "Serves 4", "Ingredients", "1 cup lentils", "Instructions", "Boil it."]
    )
    assert recipe["servings"] == 4
    assert len(recipe["ingredients"]) == 1
    assert recipe["instructions"] == ["Boil it."]


def test_two_column_ingredient_line_becomes_two_ingredients():
    recipe = _parse(
        [
            "Flax Crackers",
            "Ingredients",
            "1 ½ cups flax seeds 1/3 cup sunflower seeds optional",
            "Instructions",
            "Mix and dry.",
        ]
    )
    flax, sunflower = recipe["ingredients"]
    assert (flax["raw_text"], flax["quantity"], flax.get("kind")) == (
        "1 ½ cups flax seeds",
        1.5,
        None,
    )
    assert (sunflower["raw_text"], sunflower.get("kind")) == (
        "1/3 cup sunflower seeds optional",
        "to_taste",
    )


def test_title_label_not_stored_in_title():
    recipe = _parse(["Title: Almond Milk", "Ingredients", "1 c almonds", "Instructions", "Blend."])
    assert recipe["title"] == "Almond Milk"


def test_separator_lines_are_not_ingredients_or_steps():
    recipe = _parse(
        ["Almond Milk", "Ingredients", "---", "1 c almonds", "---", "Instructions", "***", "Blend."]
    )
    assert [i["raw_text"] for i in recipe["ingredients"]] == ["1 c almonds"]
    assert recipe["instructions"] == ["Blend."]


def test_servings_none_when_absent():
    recipe = _parse(["Test Soup", "Ingredients", "1 cup lentils", "Instructions", "Boil it."])
    assert recipe["servings"] is None


def test_named_ingredient_lists_and_preparation_headings():
    # Regression (MasalaDosa.odt, HolidayRice.doc): "DOSA PANCAKE INGREDIENTS:"
    # wasn't a heading, and "EARLY PREPARATION:" steps were read as ingredients.
    recipe = _parse(
        [
            "Masala Dosa",
            "DOSA PANCAKE INGREDIENTS:",
            "2 cups rice",
            "EARLY PREPARATION:",
            "Soak the rice.",
            "MAIN PREPARATION:",
            "Fry the dosas.",
            "Filling ingredients:",
            "6 potatoes",
            "Mix the dry ingredients",  # a step-like line inside a list: not a heading
        ]
    )
    assert [i["raw_text"] for i in recipe["ingredients"]] == [
        "2 cups rice",
        "6 potatoes",
        "Mix the dry ingredients",
    ]
    assert recipe["instructions"] == [
        "EARLY PREPARATION:",
        "Soak the rice.",
        "MAIN PREPARATION:",
        "Fry the dosas.",
    ]


def test_numbered_steps_end_the_ingredient_list():
    recipe = _parse(["Holiday Rice", "Ingredients", "2 cups rice", "1) Cook the rice."])
    assert [i["raw_text"] for i in recipe["ingredients"]] == ["2 cups rice"]
    assert recipe["instructions"] == ["1) Cook the rice."]


def test_recipe_without_headings_and_wrapped_steps():
    # Regression (dosa.txt): no headings at all, steps hard-wrapped at 70 columns.
    recipe = _parse(
        [
            "RECIPE: Dosa Crepe Pancakes",
            "SOURCE: Pat Example",
            "2 cups rice",
            "salt (to taste)",
            "1) Rinse rice in cold water.",
            "2) Soak mixture in a large bowl",
            "for at least 5 hours.",
            "3) Crush it.",
        ]
    )
    assert [i["raw_text"] for i in recipe["ingredients"]] == ["2 cups rice", "salt (to taste)"]
    assert recipe["instructions"] == [
        "1) Rinse rice in cold water.",
        "2) Soak mixture in a large bowl for at least 5 hours.",
        "3) Crush it.",
    ]


def test_recipe_without_headings_or_numbers_starts_steps_at_a_step_like_line():
    # Regression (Gluten-free Porridge.docx): no headings, unnumbered steps.
    recipe = _parse(
        [
            "Gluten-free Porridge",
            "http://www.example.com/gluten-free-porridge/",
            "1 tablespoon chia seeds",
            "¼ teaspoon sea salt (I like things super salty, so you may want to reduce this)",
            "Parchment paper",
            "Combine all ingredients in a Vitamix",
            "Blend until finely ground",
        ]
    )
    assert [i["raw_text"] for i in recipe["ingredients"]] == [
        "1 tablespoon chia seeds",
        "¼ teaspoon sea salt (I like things super salty, so you may want to reduce this)",
        "Parchment paper",
    ]
    assert recipe["instructions"] == [
        "Combine all ingredients in a Vitamix",
        "Blend until finely ground",
    ]


def test_emoji_headings_and_nutrition_estimate():
    # Regression (Chickpea Muffins.odt): emoji headings arrive as "? Ingredients:".
    recipe = _parse(
        [
            "Chickpea Muffins",
            "? Ingredients:",
            "½ cup rolled oats",
            "? Instructions:",
            "Bake for 25 minutes.",
            "? Nutrition Estimate (per muffin):",
            "Calories: ~110",
        ]
    )
    assert [i["raw_text"] for i in recipe["ingredients"]] == ["½ cup rolled oats"]
    assert recipe["instructions"] == ["Bake for 25 minutes."]
    assert recipe["nutrition"]["status"] == "stated"
    assert recipe["nutrition"]["basis_label"] == "1 muffin"
    assert recipe["nutrition"]["amounts"] == {"calories_kcal": 110}
    assert validate_recipe({**recipe, "id": "test"}) == []  # id is set on save


def test_nutrition_section_in_ingredients_is_stated_not_ingredients():
    # Regression (Apple Cinnamon Pancakes (Low-Fat, Whole Grain)): the heading
    # wasn't recognized, so the nutrition lines were parsed as ingredients.
    recipe = _parse(
        [
            "Apple Cinnamon Pancakes",
            "Ingredients",
            "1 cup oat flour",
            "Instructions",
            "Cook on a hot griddle.",
            "✅ Nutrition per Serving (2 pancakes = ½ recipe)",
            "Calories: 330g",
            "Fat: 3 g",
            "Net Carbs: 54 g",
            "Protein: 17 g",
        ]
    )
    assert [i["raw_text"] for i in recipe["ingredients"]] == ["1 cup oat flour"]
    assert recipe["instructions"] == ["Cook on a hot griddle."]
    nutrition = recipe["nutrition"]
    assert (nutrition["status"], nutrition["basis_label"]) == ("stated", "2 pancakes = ½ recipe")
    assert nutrition["amounts"]["calories_kcal"] == 330
    assert validate_recipe({**recipe, "id": "test"}) == []  # id is set on save


def test_stand_alone_nutrition_line_with_wrapped_sodium():
    # Regression (To Try/Vegetable Soup): a "Per serving" line in the steps,
    # wrapped so the sodium is on its own line.
    recipe = _parse(
        [
            "Vegetable Soup",
            "Serves 12",
            "Ingredients",
            "2 cups broth",
            "Instructions",
            "Cook on low 7-9 hours.",
            "Per serving: 88 Calories (kcal); 4g Total Fat; 5g Protein; 9g Carbohydrate;",
            "658mg Sodium",
            "Food Exchanges: 0 Grain (Starch); 1 Vegetable",
        ]
    )
    assert recipe["instructions"] == [
        "Cook on low 7-9 hours.",
        "Food Exchanges: 0 Grain (Starch); 1 Vegetable",
    ]
    nutrition = recipe["nutrition"]
    assert (nutrition["basis"], nutrition["servings"]) == ("serving", 12)
    assert nutrition["amounts"]["sodium_mg"] == 658


def test_yield_in_nutrition_block_fills_missing_servings():
    recipe = _parse(
        [
            "Keto Christmas Crinkle Cookies",
            "Ingredients",
            "1 cup almond flour",
            "Instructions",
            "Bake for 10 minutes.",
            "NUTRITION INFORMATION: YIELD: 24 SERVING SIZE: 1 cookie",
            "Amount Per Serving: CALORIES: 76TOTAL FAT: 6gCARBOHYDRATES: 2g",
        ]
    )
    assert recipe["servings"] == 24
    assert recipe["nutrition"]["basis_label"] == "1 cookie"


def test_stated_nutrition_wins_over_calculation(monkeypatch):
    def fail(recipe, index):
        raise AssertionError("stated nutrition must not be recalculated")

    monkeypatch.setattr(recipe_ingest, "calculate_recipe_nutrition", fail)
    recipe = parse_recipe_block(
        ["Pancakes", "Ingredients", "1 egg", "Instructions", "Cook.", "344 calories, 29g fat"],
        "Breakfasts",
        Path("p.txt"),
        "/abs/p.txt",
        nutrition_index={"foods": []},
    )
    assert recipe["nutrition"]["status"] == "stated"


def test_several_recipes_nutrition_in_one_block_gives_none():
    # Regression (Vegan Keto PDFs): recipes run together, each with its own line.
    recipe = _parse(
        [
            "Avocado Protein Pudding",
            "Ingredients",
            "1 avocado",
            "Instructions",
            "Blend.",
            "481 calories | 5.9g net carbs | 16.6g protein | 40.1g fat",
            "Creamy Spinach w/ Pepitas",
            "466 calories | 5g net carbs | 13.8g protein | 38.9g fat",
        ]
    )
    assert recipe["nutrition"] is None
    assert recipe["instructions"] == ["Blend.", "Creamy Spinach w/ Pepitas"]


@pytest.mark.parametrize(
    "first_line", ["M(cid:603)(cid:565)(cid:724) F(cid:704)", "Meat Free Keto:", "Breakfast:"]
)
def test_unreadable_or_heading_titles_are_not_recipes(tmp_path, first_line):
    # Regression (Vegan Keto PDFs, 2026-12-09 list review).
    path = tmp_path / "Vegan Keto" / "plan.txt"
    path.parent.mkdir()
    path.write_text(
        f"{first_line}\nIngredients\n1 avocado\nInstructions\nEat it.\n", encoding="utf-8"
    )
    assert parse_source_file(path) == []


def test_category_line_is_kept_not_parsed_as_content():
    recipe = _parse(
        ["Title: Chana masala", "Category: Entree", "---", "Ingredients", "1 c chickpeas"]
    )
    assert recipe["category"] == "Entree"
    assert [i["raw_text"] for i in recipe["ingredients"]] == ["1 c chickpeas"]


def test_file_without_a_title_line_is_named_after_the_file(tmp_path):
    path = tmp_path / "Desserts" / "ApplePie.txt"
    path.parent.mkdir()
    path.write_text("¾ cup brown sugar\n6 sliced apples\nBake at 425.\n", encoding="utf-8")

    [recipe] = parse_source_file(path)

    assert recipe["title"] == "Apple Pie"
    assert [i["raw_text"] for i in recipe["ingredients"]] == [
        "¾ cup brown sugar",
        "6 sliced apples",
    ]


def test_recipe_without_headings_or_steps_has_no_content():
    recipe = _parse(["Breads and Starches", "Cheela wraps", "Dosa"])
    assert recipe["ingredients"] == []
    assert recipe["instructions"] == []


def test_part_heading_does_not_start_a_new_recipe():
    # Regression (Gluten-Free Baked Samosas.docx): "Filling" became a recipe.
    lines = ["Samosas", "Ingredients", "flour", "Instructions", "Make dough.", "Filling", "Mix."]
    assert split_into_recipes(lines) == [lines]


# -------------------------
# Source files
# -------------------------


def test_contentless_blocks_are_not_recipes(tmp_path):
    path = tmp_path / "Breakfasts" / "Pancakes.txt"
    path.parent.mkdir()
    path.write_text(
        "Buckwheat Pancakes\nIngredients\n1 cup flour\nInstructions\nCook them.\n"
        "Second Pancakes\nIngredients\n1 cup oats\nInstructions\nCook them too.\n"
        "One Important Tip\nAlways soak the cashews first so they blend smoothly.\n",
        encoding="utf-8",
    )
    # The tip reads like a step, but it trails a recipe and has no structure.
    assert [r["title"] for r in parse_source_file(path)] == [
        "Buckwheat Pancakes",
        "Second Pancakes",
    ]


@pytest.mark.parametrize(
    "relative, expected",
    [
        ("Desserts/Cookies.pdf", True),
        ("Desserts/Cookies - Site_files/pin.jpg", False),  # a saved web page's images
        ("Recipe Book 3/Book.scriv/Files/Docs/1_synopsis.txt", False),
        ("Recipe Book 3/recipes.html/pics/4.jpg", False),
        ("Desserts/~$Cookies.docx", False),
        ("Desserts/notes.md", False),
    ],
)
def test_is_source_candidate(tmp_path, relative, expected):
    assert is_source_candidate(
        tmp_path / relative, {".pdf", ".jpg", ".txt", ".docx"}, tmp_path
    ) is (expected)


def _damaged_docx(kind, path):
    if kind == "not a zip":
        path.write_bytes(b"not a zip file")
    elif kind == "zip without the Word parts":
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("hello.txt", "hi")
    else:  # "broken XML"
        good = path.with_name("good.docx")
        Document().save(str(good))
        with zipfile.ZipFile(good) as source, zipfile.ZipFile(path, "w") as z:
            for name in source.namelist():
                broken = name == "word/document.xml"
                z.writestr(name, "<w:document><broken" if broken else source.read(name))


@pytest.mark.parametrize("kind", ["not a zip", "zip without the Word parts", "broken XML"])
def test_a_damaged_docx_falls_back_to_libreoffice(tmp_path, monkeypatch, kind):
    path = tmp_path / "damaged.docx"
    _damaged_docx(kind, path)
    monkeypatch.setattr(recipe_ingest, "_libreoffice_path", lambda: Path("soffice"))
    monkeypatch.setattr(recipe_ingest, "convert_doc_to_text", lambda doc, soffice: "converted")

    assert recipe_ingest.read_file(path) == "converted"


def test_an_unexpected_docx_error_is_not_swallowed(tmp_path, monkeypatch):
    def broken(path):
        raise RuntimeError("a bug, not a damaged file")

    def not_called(doc, soffice):
        raise AssertionError("should not fall back")

    monkeypatch.setattr(recipe_ingest, "read_docx", broken)
    monkeypatch.setattr(recipe_ingest, "convert_doc_to_text", not_called)

    with pytest.raises(RuntimeError, match="a bug"):
        recipe_ingest.read_file(tmp_path / "any.docx")


def test_one_unreadable_file_does_not_stop_the_run(tmp_path, monkeypatch):
    recipes = tmp_path / "recipes" / "Soups"
    recipes.mkdir(parents=True)
    (recipes / "good.txt").write_text(
        "Test Soup\nIngredients\n1 cup lentils\nInstructions\n1) Boil the lentils.\n",
        encoding="utf-8",
    )
    (recipes / "bad.docx").write_bytes(b"not a zip file")

    def no_libreoffice():
        raise RuntimeError("LibreOffice isn't configured")

    monkeypatch.setattr(recipe_ingest, "_libreoffice_path", no_libreoffice)
    out = tmp_path / "json"

    process_recipe_dir(tmp_path / "recipes", out, nutrition_index=None, contributor="User 1")

    titles = [json.loads(p.read_text(encoding="utf-8"))["title"] for p in out.rglob("*.json")]
    assert titles == ["Test Soup"]


def test_read_docx_includes_tables(tmp_path):
    # Regression (Raw/Barbeque Crackers.docx): the recipe was in a table and
    # only "Ingredients" came through.
    doc = Document()
    doc.add_paragraph("Barbeque Crackers")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Ingredients"
    table.cell(0, 1).text = "Instructions"
    table.cell(1, 0).text = "2 cups flax seeds"
    table.cell(1, 1).text = "Soak the seeds."
    merged = doc.add_table(rows=1, cols=2)
    merged.cell(0, 0).merge(merged.cell(0, 1)).text = "Serves 4"
    # A fill-in content control (Raw/Almond Vanilla Ice Cream.docx keeps its
    # whole recipe in these).
    paragraph = doc.add_paragraph("Author: Pat Example")._p
    sdt, content = OxmlElement("w:sdt"), OxmlElement("w:sdtContent")
    paragraph.addprevious(sdt)
    content.append(paragraph)
    sdt.append(content)
    path = tmp_path / "crackers.docx"
    doc.save(str(path))

    assert clean_lines(read_docx(path)) == [
        "Barbeque Crackers",
        "Ingredients",
        "Instructions",
        "2 cups flax seeds",
        "Soak the seeds.",
        "Serves 4",  # once, though the merged cell spans two columns
        "Author: Pat Example",
    ]


# -------------------------
# End to end on committed fixtures
# -------------------------


def test_ingest_credits_the_given_contributor(tmp_path):
    process_recipe_dir(FIXTURE_DIR, tmp_path, nutrition_index=None, contributor="User 1")

    recipes = [json.loads(p.read_text(encoding="utf-8")) for p in tmp_path.rglob("*.json")]
    assert {r["contributor"] for r in recipes} == {"User 1"}


def test_ingest_format_fixtures(tmp_path):
    process_recipe_dir(FIXTURE_DIR, tmp_path, nutrition_index=None, contributor="User 1")

    recipes = [json.loads(p.read_text(encoding="utf-8")) for p in tmp_path.rglob("*.json")]
    titles = sorted(r["title"] for r in recipes)

    # .docx and .pdf of Lentil Soup collapse to one recipe; no spurious
    # "Instructions" pseudo-recipe.
    assert titles == ["Test Lentil Soup", "Test Roasted Carrots"]
    for r in recipes:
        assert r["ingredients"], r["title"]
        assert r["instructions"], r["title"]
        assert validate_recipe(r) == []


def test_ingredient_headings_kept_and_debris_dropped():
    # Regression (Vegan Keto PDFs and others, 2026-12-11 nutrition survey).
    recipe = _parse(
        [
            "Dosa",
            "Ingredients",
            "DOSA PANCAKE:",
            "1 1/2 cups rice",
            "Elizabeth MacDowell, N.C.| http://www.meatfreeketo.com | liz@meatfreeketo.com",
            "M(cid:603)(cid:565)(cid:724) F(cid:704)",
            "Spices",
            "1 tsp cumin",
            "Instructions",
            "Soak the rice.",
        ]
    )
    assert [(i["raw_text"], i.get("kind")) for i in recipe["ingredients"]] == [
        ("DOSA PANCAKE:", "heading"),
        ("1 1/2 cups rice", None),
        ("Spices", "heading"),
        ("1 tsp cumin", None),
    ]
    assert recipe["ingredients"][1]["quantity"] == 1.5
    assert validate_recipe({**recipe, "id": "test"}) == []  # id is set on save


# -------------------------
# Where the method starts
# -------------------------


@pytest.mark.parametrize("line", ["Preparation", "Preparation:", "Steps", "How to make it:"])
def test_bare_method_headings(line):
    assert detect_section_headers(line) == "instructions"


@pytest.mark.parametrize(
    "line", ["Preparation time: 10 minutes", "EQUIPMENT INSTRUCTIONS NOTES", "Steps to success"]
)
def test_not_method_headings(line):
    assert detect_section_headers(line) != "instructions"


def test_preparation_heading_starts_the_method():
    # Regression (Spring Onion and Cheese Potato Cake): "Preparation" had no
    # colon, so the whole method was read as ingredients.
    recipe = _parse(
        [
            "Potato Cake",
            "Ingredients",
            "For the Potato Cake:",
            "6 large red bliss potatoes",
            "Preparation",
            "Add the potatoes to a large pot and cover with water.",
            "Bake for 30 minutes.",
        ]
    )
    assert [i["raw_text"] for i in recipe["ingredients"]] == [
        "For the Potato Cake:",
        "6 large red bliss potatoes",
    ]
    assert len(recipe["instructions"]) == 2


def test_step_sentence_in_ingredient_list_starts_the_method():
    # Regression (Apple Cinnamon Pancakes 2): no method heading at all.
    recipe = _parse(
        [
            "Apple Pancakes",
            "Ingredients",
            "1 cup whole wheat flour",
            "1 tsp baking powder",
            "Pour the wet mixture into the dry ingredients.",
            "Add apple:",
            "Fold in the grated apple gently.",
        ]
    )
    assert [i["raw_text"] for i in recipe["ingredients"]] == [
        "1 cup whole wheat flour",
        "1 tsp baking powder",
    ]
    assert recipe["instructions"][0] == "Pour the wet mixture into the dry ingredients."


def test_note_inside_an_ingredient_list_does_not_end_it():
    # More amounts follow, so the list isn't over.
    recipe = _parse(
        [
            "Bean Soup",
            "Ingredients",
            "2 cups dried beans",
            "Soak the beans overnight before you start.",
            "1 onion, chopped",
            "Instructions",
            "Simmer for an hour.",
        ]
    )
    assert [i["raw_text"] for i in recipe["ingredients"]][-1] == "1 onion, chopped"
    assert recipe["instructions"] == ["Simmer for an hour."]


# -------------------------
# The indexes of written recipes
# -------------------------


def test_an_updated_recipe_gives_up_its_old_hash():
    by_source, by_hash = {}, {}
    old = {"id": "soup-1", "title": "Soup", "content_hash": "old"}
    new = {"id": "soup-1", "title": "Soup", "content_hash": "new"}
    path = Path("json/Soups/soup-1.json")

    record_written_recipe(by_source, by_hash, "a.txt", old, path, "Soups")
    record_written_recipe(by_source, by_hash, "a.txt", new, path, "Soups")

    assert list(by_hash) == ["new"]
    assert by_source[("a.txt", "Soup")]["content_hash"] == "new"


def test_writing_one_recipe_leaves_the_others_indexed():
    by_source, by_hash = {}, {}
    soup = {"id": "soup-1", "title": "Soup", "content_hash": "soup"}
    stew = {"id": "stew-1", "title": "Stew", "content_hash": "stew"}

    record_written_recipe(by_source, by_hash, "a.txt", soup, Path("soup.json"), "Soups")
    record_written_recipe(by_source, by_hash, "b.txt", stew, Path("stew.json"), "Soups")

    assert sorted(by_hash) == ["soup", "stew"]


def test_an_ingredient_wrapped_onto_the_next_line_is_joined():
    recipe = _parse(
        [
            "Gazpacho",
            "Ingredients",
            "1 small mild onion (white or red),",
            "peeled and roughly cut into chunks",
            "1 clove garlic",
            "Instructions",
            "Blend.",
        ]
    )
    onion, garlic = recipe["ingredients"]
    assert (
        onion["raw_text"] == "1 small mild onion (white or red), peeled and roughly cut into chunks"
    )
    assert garlic["raw_text"] == "1 clove garlic"
