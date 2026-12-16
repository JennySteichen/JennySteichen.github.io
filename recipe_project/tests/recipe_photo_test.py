"""Tests for reading a photo of a recipe into a draft (recipe_photo.py)."""

import io
import shutil
from typing import Any

import pytesseract
import pytest
from PIL import Image

from astras_recipe_app import recipe_photo
from astras_recipe_app.recipe_photo import PhotoError, draft_from_text, ocr_photo, photo_extension
from astras_recipe_app.schema_validator import validate_recipe

RECIPE_TEXT = """Homemade Cocoa

Ingredients

2 cups milk
2 Tbsp cocoa powder

Instructions

1) Heat the milk in a pot.
2) Whisk in the cocoa.
"""


def image_bytes(image_format="JPEG", size=(200, 100), **save_options):
    buffer = io.BytesIO()
    Image.new("RGB", size, "white").save(buffer, image_format, **save_options)
    return buffer.getvalue()


class SeenImage:
    """Stands in for pytesseract.image_to_string and keeps the image it was given."""

    def __init__(self, text="some words"):
        self.text = text
        self.image = None

    def __call__(self, image):
        self.image = image
        return self.text


@pytest.fixture(autouse=True)
def restore_tesseract_command():
    settings: Any = pytesseract.pytesseract
    before = settings.tesseract_cmd
    yield
    settings.tesseract_cmd = before


# -------------------------
# Is it a usable photo?
# -------------------------


@pytest.mark.parametrize("image_format, extension", [("JPEG", ".jpg"), ("PNG", ".png")])
def test_jpeg_and_png_photos_are_accepted(image_format, extension):
    assert photo_extension(image_bytes(image_format)) == extension


@pytest.mark.parametrize(
    "data, message",
    [
        (b"", "Choose a photo first"),
        (b"%PDF-1.7 not an image", "isn't a photo"),
        (image_bytes("JPEG")[:100], "isn't a photo"),  # cut off
        (image_bytes("GIF"), "JPEG or PNG"),
        (image_bytes("BMP"), "JPEG or PNG"),
    ],
)
def test_other_files_are_refused_with_a_plain_message(data, message):
    with pytest.raises(PhotoError, match=message):
        photo_extension(data)


def test_a_photo_over_the_size_limit_is_refused(monkeypatch):
    monkeypatch.setattr(recipe_photo, "MAX_PHOTO_BYTES", 1000)

    with pytest.raises(PhotoError, match="too large"):
        photo_extension(image_bytes("PNG", size=(400, 400)))


# -------------------------
# Reading the text
# -------------------------


def test_the_photo_is_prepared_and_the_text_returned(monkeypatch):
    reader = SeenImage("Cocoa\n2 cups milk")
    monkeypatch.setattr(pytesseract, "image_to_string", reader)

    text = ocr_photo(image_bytes(size=(4000, 3000)), "C:/tools/tesseract.exe")

    assert text == "Cocoa\n2 cups milk"
    assert pytesseract.pytesseract.tesseract_cmd == "C:/tools/tesseract.exe"
    assert reader.image is not None
    assert reader.image.mode == "L"  # grey
    assert max(reader.image.size) <= recipe_photo.MAX_SIDE_PIXELS


def test_a_photo_a_phone_stored_sideways_is_turned_upright(monkeypatch):
    reader = SeenImage()
    monkeypatch.setattr(pytesseract, "image_to_string", reader)
    image = Image.new("RGB", (300, 100), "white")
    exif = Image.Exif()
    exif[0x0112] = 6  # "rotate 90 degrees to display"
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", exif=exif)

    ocr_photo(buffer.getvalue())

    assert reader.image is not None
    assert reader.image.size == (100, 300)


def test_without_a_tesseract_setting_the_installed_command_is_left_alone(monkeypatch):
    monkeypatch.setattr(pytesseract, "image_to_string", SeenImage())
    settings: Any = pytesseract.pytesseract
    settings.tesseract_cmd = "already-set"

    ocr_photo(image_bytes(), None)

    assert pytesseract.pytesseract.tesseract_cmd == "already-set"


@pytest.mark.parametrize(
    "error, message",
    [
        (pytesseract.TesseractNotFoundError(), "isn't set up"),
        (pytesseract.TesseractError(1, "boom"), "couldn't be read"),
    ],
)
def test_a_reader_that_fails_gives_a_plain_message(monkeypatch, error, message):
    def broken(image):
        raise error

    monkeypatch.setattr(pytesseract, "image_to_string", broken)

    with pytest.raises(PhotoError, match=message):
        ocr_photo(image_bytes())


@pytest.mark.parametrize("text", ["", "  \n\n", "--- 12 ---", "| / \\"])
def test_a_photo_with_no_writing_is_refused(monkeypatch, text):
    monkeypatch.setattr(pytesseract, "image_to_string", SeenImage(text))

    with pytest.raises(PhotoError, match="any writing"):
        ocr_photo(image_bytes())


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="Tesseract is not installed")
def test_real_tesseract_reads_a_rendered_line_of_text():
    from PIL import ImageDraw, ImageFont

    image = Image.new("RGB", (900, 200), "white")
    try:
        font = ImageFont.load_default(size=60)
    except TypeError:  # an older Pillow
        pytest.skip("this Pillow can't draw large text")
    ImageDraw.Draw(image).text((30, 60), "Homemade Cocoa", fill="black", font=font)
    buffer = io.BytesIO()
    image.save(buffer, "PNG")

    assert "Cocoa" in ocr_photo(buffer.getvalue())


# -------------------------
# From text to a draft recipe
# -------------------------


def test_the_text_becomes_a_draft_recipe_that_fits_the_schema():
    recipe = draft_from_text(RECIPE_TEXT, "Uploaded", "User 1")

    assert recipe["title"] == "Homemade Cocoa"
    assert [i["raw_text"] for i in recipe["ingredients"]] == ["2 cups milk", "2 Tbsp cocoa powder"]
    assert recipe["instructions"] == ["1) Heat the milk in a pot.", "2) Whisk in the cocoa."]
    assert recipe["meal_type"] == "Uploaded"
    assert recipe["contributor"] == "User 1"
    assert recipe["source"] == {"file_path": "photo upload", "file_type": "jpg"}
    assert recipe["id"].startswith("homemade-cocoa-")
    assert validate_recipe(recipe) == []


def test_two_drafts_of_the_same_text_get_different_ids():
    first = draft_from_text(RECIPE_TEXT, "Uploaded", "User 1")
    second = draft_from_text(RECIPE_TEXT, "Uploaded", "User 1")

    assert first["id"] != second["id"]


def test_text_that_starts_with_an_amount_gets_a_placeholder_title():
    recipe = draft_from_text("2 cups milk\n1 Tbsp honey\nHeat gently.", "Uploaded", "User 1")

    assert recipe["title"] == recipe_photo.UNTITLED
    assert [i["raw_text"] for i in recipe["ingredients"]][:2] == ["2 cups milk", "1 Tbsp honey"]


def test_text_with_no_structure_still_makes_a_draft_to_fix_by_hand():
    recipe = draft_from_text("Grandma's soup\nsomething about onions", "Uploaded", "User 1")

    assert recipe["title"] == "Grandma's soup"
    assert validate_recipe(recipe) == []


@pytest.mark.parametrize("text", ["", "   \n \n"])
def test_text_with_no_lines_is_refused(text):
    with pytest.raises(PhotoError):
        draft_from_text(text, "Uploaded", "User 1")
