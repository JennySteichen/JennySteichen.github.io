"""Tests for reading a photo of a recipe into a draft (recipe_photo.py)."""

import io
import os
import shutil
import sys
import time

import pytest
from PIL import Image, ImageDraw, ImageFont

from astras_recipe_app import recipe_photo
from astras_recipe_app.photo_reader import pack
from astras_recipe_app.recipe_photo import (
    PhotoError,
    PhotoTimeoutError,
    check_upload,
    draft_from_text,
    read_photos,
)
from astras_recipe_app.schema_validator import validate_recipe

RECIPE_TEXT = """Homemade Cocoa

Ingredients

2 cups milk
2 Tbsp cocoa powder

Instructions

1) Heat the milk in a pot.
2) Whisk in the cocoa.
"""
JPEG = b"\xff\xd8\xff and the rest"
TESSERACT = os.environ.get("TESSERACT_PATH") or shutil.which("tesseract")


def use_helper(monkeypatch, script):
    """Run this Python code as the helper process instead of photo_reader."""
    code = "import os, sys, time; data = sys.stdin.buffer.read(); out = sys.stdout.buffer\n"
    monkeypatch.setattr(recipe_photo, "HELPER_COMMAND", (sys.executable, "-I", "-c", code + script))


# -------------------------
# The checks before a photo joins the line
# -------------------------


@pytest.mark.parametrize("start", [JPEG, b"\x89PNG\r\n\x1a\n"])
def test_jpeg_and_png_photos_are_accepted(start):
    check_upload([(1000, start)])


@pytest.mark.parametrize(
    "size, start, message",
    [
        (0, b"", "Choose a photo first"),
        (1000, b"%PDF-1.7 not an image", "isn't a photo"),
        (1000, b"GIF89a", "JPEG or PNG"),
        (recipe_photo.MAX_PHOTO_BYTES + 1, JPEG, "too large .the limit is 15 MB"),
    ],
)
def test_other_files_are_refused_with_a_plain_message(size, start, message):
    with pytest.raises(PhotoError, match=message):
        check_upload([(size, start)])


def test_a_file_that_is_not_a_photo_never_reaches_the_helper(monkeypatch):
    monkeypatch.setattr(recipe_photo, "HELPER_COMMAND", ("no-such-program",))

    with pytest.raises(PhotoError, match="isn't a photo"):
        read_photos([b"%PDF-1.7 not an image"])


# -------------------------
# The helper process
# -------------------------


def test_the_helper_gets_the_photo_and_its_text_and_jpeg_come_back(monkeypatch):
    use_helper(
        monkeypatch,
        "import json; text = 'Cocoa ' + sys.argv[1]; pages = [{'text': text, 'title': None}]\n"
        """out.write(json.dumps({"pages": pages}).encode() + b"\\n" + data + b"\\nkept")""",
    )

    page = read_photos([JPEG], "tesseract-here")

    assert page.text == "Cocoa tesseract-here"
    assert page.jpeg == pack([JPEG]) + b"\nkept"  # a line break inside the photo is part of it


def test_the_helper_does_not_get_the_apps_secrets(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "hidden")
    monkeypatch.setenv("COGNITO_CLIENT_SECRET", "hidden")
    use_helper(
        monkeypatch,
        "import json; pages = [{'text': ' '.join(os.environ), 'title': None}]\n"
        "out.write(json.dumps({'pages': pages}).encode())",
    )

    names = read_photos([JPEG]).text.upper().split()

    assert "OMP_THREAD_LIMIT" in names
    assert not [name for name in names if "SECRET" in name]


def test_a_helper_that_hangs_is_stopped(monkeypatch):
    monkeypatch.setattr(recipe_photo, "HELPER_SECONDS", 0.5)
    use_helper(monkeypatch, "time.sleep(60)")
    started = time.monotonic()

    with pytest.raises(PhotoTimeoutError):
        read_photos([JPEG])

    assert time.monotonic() - started < 20


def test_the_helpers_own_timeout_is_passed_on(monkeypatch):
    use_helper(monkeypatch, """out.write(b'{"timed_out": true}')""")

    with pytest.raises(PhotoTimeoutError):
        read_photos([JPEG])


def test_a_problem_the_helper_found_is_passed_on(monkeypatch):
    use_helper(monkeypatch, """out.write(b'{"problem": "Too many pixels.", "page": 1}')""")

    with pytest.raises(PhotoError, match="Too many pixels."):
        read_photos([JPEG])


def test_two_pages_are_read_as_one_recipe_with_the_first_title_found(monkeypatch):
    use_helper(
        monkeypatch,
        "import json; pages = [{'text': 'Cocoa\\n2 cups milk', 'title': None},"
        " {'text': 'Heat it.', 'title': 'Variations'}]\n"
        "out.write(json.dumps({'pages': pages}).encode() + b'\\nboth')",
    )

    page = read_photos([JPEG, JPEG])

    assert page.text == "Cocoa\n2 cups milk\n\nHeat it."
    assert page.title == "Variations"
    assert page.jpeg == b"both"


@pytest.mark.parametrize(
    "reply, message",
    [
        ('{"problem": "Too many pixels.", "page": 2}', "Page 2: Too many pixels."),
        (
            '{"pages": [{"text": "Cocoa", "title": null}, {"text": "", "title": null}]}',
            "Page 2: We",
        ),
    ],
)
def test_a_problem_with_one_of_two_pages_says_which(monkeypatch, reply, message):
    use_helper(monkeypatch, f"out.write(b'{reply}')")

    with pytest.raises(PhotoError, match=message):
        read_photos([JPEG, JPEG])


def test_two_photos_get_twice_the_time_and_are_too_large_only_together(monkeypatch):
    monkeypatch.setattr(recipe_photo, "HELPER_SECONDS", 0.6)
    use_helper(monkeypatch, "time.sleep(0.9); out.write(b'{\"timed_out\": true}')")

    with pytest.raises(PhotoTimeoutError):  # the helper's own answer, not stopped at 0.6
        read_photos([JPEG, JPEG])

    half = recipe_photo.MAX_PHOTO_BYTES // 2 + 1
    check_upload([(half, JPEG)])
    with pytest.raises(PhotoError, match="too large together"):
        check_upload([(half, JPEG), (half, JPEG)])
    with pytest.raises(PhotoError, match="Page 2: That file isn't a photo"):
        check_upload([(10, JPEG), (10, b"%PDF")])


@pytest.mark.parametrize("script", ["raise SystemExit('broke')", "pass"])
def test_a_helper_that_ends_without_an_answer_is_logged(monkeypatch, caplog, script):
    use_helper(monkeypatch, script)

    with pytest.raises(PhotoError, match="couldn't be read"):
        read_photos([JPEG])

    assert "The photo helper ended with code" in caplog.text


@pytest.mark.parametrize("text", ["", "--- 12 ---", "| /"])
def test_a_photo_with_no_writing_is_refused(monkeypatch, text):
    use_helper(monkeypatch, f"""out.write(b'{{"pages": [{{"text": "{text}", "title": null}}]}}')""")

    with pytest.raises(PhotoError, match="any writing"):
        read_photos([JPEG])


def test_the_real_helper_starts_and_refuses_a_broken_photo():
    with pytest.raises(PhotoError, match="isn't a photo"):
        read_photos([JPEG])


@pytest.mark.skipif(TESSERACT is None, reason="Tesseract is not installed")
def test_real_tesseract_reads_a_rendered_line_of_text():
    image = Image.new("RGB", (900, 200), "white")
    font = ImageFont.load_default(size=60)
    ImageDraw.Draw(image).text((30, 60), "Homemade Cocoa", fill="black", font=font)
    buffer = io.BytesIO()
    image.save(buffer, "PNG")

    page = read_photos([buffer.getvalue()], TESSERACT)

    assert "Cocoa" in page.text
    assert Image.open(io.BytesIO(page.jpeg)).size == (900, 200)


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


def test_the_details_and_notes_on_the_page_are_kept():
    text = (
        "A warm drink for cold evenings, and children love it.\n\n"
        "HOMEMADE COCOA\n\n2 cups milk\n¥, cup cocoa powder\n\n"
        "Yield: 2 servings\nPrep time: 5 minutes\nCook time: 1 hour 10 minutes\n\n"
        "Heat the milk in a pot until steaming.\nWhisk in the cocoa powder and serve."
    )

    recipe = draft_from_text(text, "Uploaded", "User 1", "HOMEMADE COCOA")

    assert recipe["servings"] == 2
    assert recipe["time"] == {"prep_minutes": 5, "cook_minutes": 70}
    assert recipe["notes"] == "A warm drink for cold evenings, and children love it."
    assert [i["raw_text"] for i in recipe["ingredients"]] == ["2 cups milk", "? cup cocoa powder"]
    assert len(recipe["instructions"]) == 2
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
