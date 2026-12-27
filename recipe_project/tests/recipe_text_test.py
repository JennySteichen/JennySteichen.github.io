"""Tests for turning pasted text or a text file into a draft (recipe_text.py)."""

import codecs

import pytest

from astras_recipe_app.recipe_text import TextError, decode_file, draft_from_text
from astras_recipe_app.schema_validator import validate_recipe

EMAIL = """Hi! Here's the cornbread recipe you asked for.

Grandma's Cornbread
Serves 8

1 cup cornmeal
1 cup flour
2 eggs

Mix the dry things together. Beat the eggs into the milk and stir it all
together. Bake at 400 for 20 minutes.

Love, Aunt B"""


def test_an_email_becomes_a_draft_and_keeps_its_other_lines_as_notes():
    recipe = draft_from_text(EMAIL, "Breads and Starches", "User 1")

    assert recipe["title"] == "Grandma's Cornbread"
    assert recipe["servings"] == 8
    assert [i["raw_text"] for i in recipe["ingredients"]] == [
        "1 cup cornmeal",
        "1 cup flour",
        "2 eggs",
    ]
    assert len(recipe["instructions"]) == 1
    assert recipe["notes"] == "Hi! Here's the cornbread recipe you asked for.\n\nLove, Aunt B"
    assert recipe["source"] == {"file_path": "pasted text", "file_type": "txt"}
    assert recipe["contributor"] == "User 1"
    assert validate_recipe(recipe) == []


@pytest.mark.parametrize(
    "name, title", [("Aunt_B-cornbread.txt", "Aunt B cornbread"), ("123.txt", "Recipe from text")]
)
def test_a_file_without_a_title_is_named_after_the_file(name, title):
    recipe = draft_from_text("1 cup cornmeal\n1 cup flour\nBake it.", "Other", "User 1", name)

    assert recipe["title"] == title
    assert recipe["source"]["file_path"] == "text file"


@pytest.mark.parametrize(
    "data",
    [
        "Café".encode(),
        codecs.BOM_UTF8 + "Café".encode(),
        "Café".encode("utf-16"),
        "Café".encode("cp1252"),
    ],
)
def test_text_files_from_any_computer_are_read(data):
    assert decode_file(data) == "Café"


@pytest.mark.parametrize(
    "data", [b"%PDF-1.7", b"PK\x03\x04", b"{\\rtf1 Soup}", b"\x00\x01binary", b"x" * 300_000]
)
def test_files_that_are_not_text_are_refused(data):
    with pytest.raises(TextError):
        decode_file(data)
