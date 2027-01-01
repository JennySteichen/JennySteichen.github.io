"""Tests for the helper process that opens and reads one photo (photo_reader.py)."""

import io
import json
import sys
import types
from typing import Any

import pytesseract
import pytest
from PIL import Image

from astras_recipe_app import photo_reader
from astras_recipe_app.page_layout import Sheet
from astras_recipe_app.photo_reader import PhotoError, open_photo, read_page, reply_to


def image_bytes(image_format="JPEG", size=(200, 100), **save_options):
    buffer = io.BytesIO()
    Image.new("RGB", size, "white").save(buffer, image_format, **save_options)
    return buffer.getvalue()


def phone_exif():
    """The hidden details of a photo held sideways, with the phone's maker."""
    exif = Image.Exif()
    exif[0x0112] = 6  # "rotate 90 degrees to display"
    exif[0x010F] = "Phone maker"
    return exif


def split_reply(reply):
    first_line, _, jpeg = reply.partition(b"\n")
    return json.loads(first_line), jpeg


@pytest.fixture(autouse=True)
def restore_tesseract_command():
    settings: Any = pytesseract.pytesseract
    before = settings.tesseract_cmd
    yield
    settings.tesseract_cmd = before


def words_found(*lines):
    """What Tesseract answers for lines given as (text, top, height, how sure, block)."""
    found = {key: [] for key in ("text", "conf", "top", "height", *NUMBERS, "left", "width")}
    for number, (text, top, height, sure, block) in enumerate(lines):
        for place, word in enumerate(("", *text.split())):  # also the line itself, no text
            left = 10 + 60 * place
            values = (word, sure if word else -1, top, height, block, 1, number, left, 50)
            for key, value in zip(found, values, strict=True):
                found[key].append(value)
    return found


NUMBERS = ("block_num", "par_num", "line_num")
COCOA = words_found(("Cocoa", 10, 20, 95, 1), ("2 cups milk", 40, 20, 95, 1))


class FakeTesseract:
    """Finds the page upright and reads `words`; keeps the pictures it was given to read."""

    def __init__(self):
        self.words = COCOA
        self.turn = {"rotate": 0, "orientation_conf": 20.0}
        self.seen = []

    def image_to_osd(self, image, config, timeout, output_type):
        return self.turn

    def image_to_data(self, image, config, timeout, output_type):
        self.seen.append(image)
        return self.words


@pytest.fixture
def fake_tesseract(monkeypatch):
    fake = FakeTesseract()
    monkeypatch.setattr(pytesseract, "image_to_osd", fake.image_to_osd)
    monkeypatch.setattr(pytesseract, "image_to_data", fake.image_to_data)
    return fake


@pytest.mark.parametrize("image_format", ["JPEG", "PNG"])
def test_a_large_photo_is_made_grey_and_smaller(image_format):
    photo = open_photo(image_bytes(image_format, size=(4000, 3000)))

    assert photo.mode == "L"
    assert photo.size == (3000, 2250)


def test_a_photo_a_phone_stored_sideways_is_turned_upright():
    assert open_photo(image_bytes(size=(300, 100), exif=phone_exif())).size == (100, 300)


@pytest.mark.parametrize(
    "data",
    [b"", b"%PDF-1.7", image_bytes("JPEG")[:100], image_bytes("GIF"), image_bytes("BMP")],
)
def test_other_files_are_refused(data):
    with pytest.raises(PhotoError, match="isn't a photo"):
        open_photo(data)


def test_a_photo_claiming_to_be_enormous_is_refused_before_it_is_decoded(monkeypatch):
    def decode(self):
        raise AssertionError("it was decoded")

    data = image_bytes("PNG")
    monkeypatch.setattr(photo_reader, "MAX_PIXELS", 1000)
    monkeypatch.setattr("PIL.PngImagePlugin.PngImageFile.load", decode)

    with pytest.raises(PhotoError, match="too many pixels"):
        open_photo(data)


def test_the_reply_has_the_text_and_a_copy_without_hidden_details(fake_tesseract):
    reply, jpeg = split_reply(reply_to([image_bytes(exif=phone_exif(), comment=b"at home")]))

    assert reply == {"pages": [{"text": "Cocoa\n2 cups milk", "title": None}]}
    kept = Image.open(io.BytesIO(jpeg))
    assert kept.format == "JPEG"
    assert kept.size == (100, 200)
    assert not kept.getexif()
    assert b"Phone maker" not in jpeg
    assert b"at home" not in jpeg


def test_the_tesseract_setting_is_used_and_the_installed_one_otherwise(fake_tesseract):
    settings: Any = pytesseract.pytesseract
    settings.tesseract_cmd = "already-set"

    reply_to([image_bytes()])
    assert settings.tesseract_cmd == "already-set"

    reply_to([image_bytes()], "C:/tools/tesseract.exe")
    assert settings.tesseract_cmd == "C:/tools/tesseract.exe"


@pytest.mark.parametrize(
    "error, key, message",
    [
        (pytesseract.TesseractNotFoundError(), "problem", "isn't set up"),
        (pytesseract.TesseractError(1, "boom"), "problem", "couldn't be read"),
        (RuntimeError("Tesseract process timeout"), "timed_out", "True"),
    ],
)
def test_a_failure_is_a_plain_reply_with_no_photo(monkeypatch, error, key, message):
    def broken(image, config, timeout, output_type):
        raise error

    monkeypatch.setattr(pytesseract, "image_to_osd", broken)
    monkeypatch.setattr(pytesseract, "image_to_data", broken)

    reply, jpeg = split_reply(reply_to([image_bytes()]))

    assert message in str(reply[key])
    assert jpeg == b""


def test_the_photos_are_unpacked_as_they_were_packed():
    photos = [b"", b"\xff\xd8 first", b"\n second\n"]

    assert photo_reader.unpack(photo_reader.pack(photos)) == photos


def test_a_problem_with_the_second_page_says_so(fake_tesseract):
    reply, jpeg = split_reply(reply_to([image_bytes(), b"not a photo"]))

    assert reply == {"problem": photo_reader.NOT_A_PHOTO, "page": 2}
    assert jpeg == b""


@pytest.mark.parametrize("sure, size", [(20.0, (100, 200)), (1.0, (200, 100))])
def test_a_sideways_page_is_turned_when_tesseract_is_sure(fake_tesseract, sure, size):
    fake_tesseract.turn = {"rotate": 270, "orientation_conf": sure}

    photo, _ = read_page(open_photo(image_bytes()))

    assert photo.size == size
    assert fake_tesseract.seen[0].size == size


def test_one_time_limit_covers_every_question(monkeypatch, fake_tesseract):
    monkeypatch.setattr(photo_reader, "READ_SECONDS", 0)

    reply, _ = split_reply(reply_to([image_bytes()]))

    assert reply == {"timed_out": True}


def test_lines_are_grouped_by_where_they_are_on_the_sheet(monkeypatch, fake_tesseract):
    sheet = Sheet(Image.new("L", (500, 500), 255), [0, 100])
    monkeypatch.setattr(photo_reader.page_layout, "lay_out", lambda photo: sheet)
    fake_tesseract.words = words_found(
        ("Heat the milk slowly, then whisk the cocoa", 110, 20, 90, 1),
        ("two cups whole milk", 10, 20, 90, 1),
        ("some dark cocoa powder", 40, 20, 90, 1),
        ("smudge from the picture", 70, 20, 10, 1),
    )

    _, page = read_page(open_photo(image_bytes()))

    assert page.text == (
        "two cups whole milk\nsome dark cocoa powder\n\nHeat the milk slowly, then whisk the cocoa"
    )
    assert fake_tesseract.seen == [sheet.image]


@pytest.mark.parametrize(
    "largest, title",
    [
        ([("Homemade Cocoa", 36, 95)], "Homemade Cocoa"),
        ([("Homemade Cocoa", 36, 95), ("With Cinnamon", 34, 95)], "Homemade Cocoa With Cinnamon"),
        ([("Homemade Cocoa", 26, 95)], None),  # no larger than other lines get
        ([("Homemade Cocoa", 36, 40)], None),  # more likely a picture
        ([("until it is hot.", 36, 95)], None),
    ],
)
def test_the_title_is_the_line_in_clearly_the_largest_letters(fake_tesseract, largest, title):
    lines = [(text, 50 * i, height, sure, 1) for i, (text, height, sure) in enumerate(largest)]
    rest = [(f"cups of milk {n}", 200 + 30 * n, 20, 95, 2) for n in range(5)]
    fake_tesseract.words = words_found(*lines, *rest)

    _, page = read_page(open_photo(image_bytes()))

    assert page.title == title


SALT = words_found(("Salt", 10, 20, 95, 1), ("¥, teaspoon salt", 40, 20, 95, 1))


def test_an_amount_that_was_misread_is_read_again_from_its_cut_out(monkeypatch, fake_tesseract):
    cut_outs = []

    def read_fraction(crop, read):
        cut_outs.append(crop.size)
        return "¼"

    monkeypatch.setattr(photo_reader.fraction_reader, "read_fraction", read_fraction)
    fake_tesseract.words = SALT

    _, page = read_page(open_photo(image_bytes()))

    assert page.text == "Salt\n¼ teaspoon salt"
    assert cut_outs == [(58, 28)]  # the word, 50 by 20, and 4 pixels of paper around it


def test_an_amount_that_still_cannot_be_read_is_left_as_it_was(monkeypatch, fake_tesseract):
    monkeypatch.setattr(photo_reader.fraction_reader, "read_fraction", lambda crop, read: None)
    fake_tesseract.words = SALT

    assert read_page(open_photo(image_bytes()))[1].text == "Salt\n¥, teaspoon salt"


@pytest.mark.parametrize("why", ["time is short", "time ran out", "too many looks"])
def test_the_closer_read_stops_and_what_was_read_stays(monkeypatch, fake_tesseract, why):
    def read_fraction(crop, read):
        if why == "time ran out":
            raise photo_reader.PhotoTimeoutError
        return "¼"

    monkeypatch.setattr(photo_reader.fraction_reader, "read_fraction", read_fraction)
    if why == "time is short":
        monkeypatch.setattr(photo_reader._Tesseract, "time_left", lambda self: 1.0)
    if why == "too many looks":
        monkeypatch.setattr(photo_reader.fraction_reader, "MAX_LOOKS", 1)
    fake_tesseract.words = words_found(
        ("¥, cup milk", 10, 20, 95, 1), ("% cup cream", 40, 20, 95, 1)
    )

    text = read_page(open_photo(image_bytes()))[1].text

    expected = {
        "time is short": "¥, cup milk\n% cup cream",
        "time ran out": "¥, cup milk\n% cup cream",
        "too many looks": "¼ cup milk\n% cup cream",
    }
    assert text == expected[why]


def test_one_character_or_a_line_of_them_is_asked_of_tesseract(monkeypatch):
    asked = []

    def image_to_string(picture, config, timeout, output_type):
        asked.append(config)
        return {"text": " 12\n"}

    monkeypatch.setattr(pytesseract, "image_to_string", image_to_string)
    tesseract = photo_reader._Tesseract(None)
    picture = Image.new("L", (10, 10), 255)

    assert tesseract.characters(picture, "12") == "12"
    assert tesseract.characters(picture, "12", single=True) == "12"
    assert asked == [
        "--psm 7 -c tessedit_char_whitelist=12",
        "--psm 10 -c tessedit_char_whitelist=12",
    ]


def test_a_character_tesseract_fails_on_is_empty(monkeypatch):
    def image_to_string(picture, config, timeout, output_type):
        raise pytesseract.TesseractError(1, "failed")

    monkeypatch.setattr(pytesseract, "image_to_string", image_to_string)

    assert photo_reader._Tesseract(None).characters(Image.new("L", (9, 9)), "1") == ""


def test_the_command_reads_standard_input_and_writes_standard_output(monkeypatch, fake_tesseract):
    out = io.BytesIO()
    monkeypatch.setattr(photo_reader, "_be_stopped_first", lambda: None)  # not the test run!
    packed = photo_reader.pack([image_bytes(), image_bytes(size=(150, 60))])
    monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(buffer=io.BytesIO(packed)))
    monkeypatch.setattr(sys, "stdout", types.SimpleNamespace(buffer=out))

    assert photo_reader.main(["tesseract-here"]) == 0

    reply, jpeg = split_reply(out.getvalue())
    assert [page["text"] for page in reply["pages"]] == ["Cocoa\n2 cups milk"] * 2
    assert Image.open(io.BytesIO(jpeg)).size == (200, 160)  # the pages one above the other
