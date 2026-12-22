"""Tests for the second, closer read of amounts such as ¼ and 1½ (fraction_reader.py)."""

import os
import shutil

import pytest
from PIL import Image, ImageDraw, ImageFont

from astras_recipe_app import fraction_reader
from astras_recipe_app.fraction_reader import needs_second_look, read_fraction, with_amount
from astras_recipe_app.photo_reader import _Tesseract

TESSERACT = os.environ.get("TESSERACT_PATH") or shutil.which("tesseract")
TOP, BOTTOM, WHOLE = (
    fraction_reader.TOP_DIGITS,
    fraction_reader.BOTTOM_DIGITS,
    fraction_reader.WHOLE_DIGITS,
)


@pytest.mark.parametrize(
    ("word", "after", "first"),
    [
        ("¥,", "teaspoon", True),  # ¼
        ("%", "cup", True),
        ("Y%", "cup", False),
        ("¥Y2", "teaspoon", True),
        ("1%", "teaspoons", True),  # 1½
        ("1/2", "c.", True),  # may have been 1½
        ("4", "cup", True),  # ¼: four would be "cups"
        ("4,", "teaspoon", True),
        ("Ve", "c.", True),
        ("1%-inch-long", "pieces.", False),
        ("1/-inch", "(1.25-cm)", False),
    ],
)
def test_a_word_where_an_amount_was_misread_is_looked_at_again(word, after, first):
    assert needs_second_look(word, after, first)


@pytest.mark.parametrize(
    ("word", "after", "first"),
    [
        ("it’s", "nice", False),  # a word, with a mark in it
        ("don't", "overbake!", False),
        ("2", "cups", True),
        ("1", "cup", True),
        ("4", "cups", True),
        ("Ve", "c.", False),  # not where an amount starts
        ("Heat", "the", True),
        ("", "cup", True),
        ("-inch", "thick", False),
    ],
)
def test_a_clean_amount_or_a_word_is_left_alone(word, after, first):
    assert not needs_second_look(word, after, first)


@pytest.mark.parametrize(
    ("word", "amount", "expected"),
    [("¥,", "¼", "¼"), ("1%-inch-long", "1½", "1½-inch-long"), ("1/2", "1½", "1½")],
)
def test_the_amount_replaces_what_was_read_and_the_inch_after_it_stays(word, amount, expected):
    assert with_amount(word, amount) == expected


# -------------------------
# Reading a cut-out
# -------------------------


def drawn(whole=False, top=True, bottom=True, touching=False, hyphen=False, slash=True):
    """A cut-out like Tesseract's: a fraction drawn as blocks, a slash between them."""
    crop = Image.new("L", (110, 52), 255)
    draw = ImageDraw.Draw(crop)
    left = 4
    if whole:
        draw.rectangle((4, 6, 11, 45), fill=0)  # the whole number: full height
        left = 22
    if top:
        draw.rectangle((left, 6, left + 7, 20), fill=0)
    if slash:
        draw.line((left + 8, 45, left + 22, 6), fill=0, width=3)
    if touching:  # the top digit drawn into the slash
        draw.rectangle((left + 8, 6, left + 20, 18), fill=0)
    if bottom:
        draw.rectangle((left + 18, 30, left + 25, 45), fill=0)  # under the slash
    if hyphen:
        draw.rectangle((left + 36, 24, left + 46, 27), fill=0)
        draw.rectangle((left + 52, 6, left + 58, 45), fill=0)  # the "i" of inch, full height
    return crop


class Reader:
    """Stands in for Tesseract: answers by the characters allowed, and notes each question."""

    def __init__(self, rows, alone=None):
        self.rows, self.alone, self.asked = rows, alone or {}, []

    def __call__(self, picture, allowed, single):
        self.asked.append((allowed, single))
        if single:
            answers = self.alone.get(allowed, [])
            return answers.pop(0) if answers else ""
        return self.rows.get(allowed, "")


def test_a_fraction_is_read_from_its_top_and_bottom_digits():
    reader = Reader({TOP: "1111", BOTTOM: "4444"})

    assert read_fraction(drawn(), reader) == "¼"
    assert reader.asked == [(TOP, False), (BOTTOM, False)]  # one call each


def test_a_whole_number_before_it_is_read_too():
    assert read_fraction(drawn(whole=True), Reader({TOP: "1", BOTTOM: "22", WHOLE: "111"})) is None
    assert read_fraction(drawn(whole=True), Reader({TOP: "11", BOTTOM: "22", WHOLE: "33"})) == "3½"


def test_a_whole_number_that_cannot_be_read_gives_nothing_rather_than_only_the_fraction():
    assert read_fraction(drawn(whole=True), Reader({TOP: "1111", BOTTOM: "2222"})) is None


@pytest.mark.parametrize(
    "rows",
    [
        {TOP: "1122", BOTTOM: "2222"},  # as many say 1 as 2
        {TOP: "1111", BOTTOM: "6666"},  # 1/6 isn't in recipes
        {TOP: "", BOTTOM: "4444"},
    ],
)
def test_digits_that_disagree_or_make_no_kitchen_fraction_give_nothing(rows):
    assert read_fraction(drawn(), Reader(rows)) is None


def test_a_digit_left_out_of_the_row_is_read_alone_until_two_reads_agree():
    reader = Reader({TOP: "1", BOTTOM: "4444"}, alone={TOP: ["", "1", "1"]})

    assert read_fraction(drawn(), reader) == "¼"
    assert reader.asked.count((TOP, True)) == 3


def test_reads_alone_that_never_agree_give_nothing():
    reader = Reader({TOP: "", BOTTOM: "4444"}, alone={TOP: ["1", "2", "3", "5"]})

    assert read_fraction(drawn(), reader) is None


def test_the_part_after_a_hyphen_is_left_out():
    assert read_fraction(drawn(hyphen=True), Reader({TOP: "11", BOTTOM: "22"})) == "½"


def test_a_top_digit_drawn_into_the_slash_is_read_from_the_slashs_top_left():
    reader = Reader({TOP: "11", BOTTOM: "22"})

    assert read_fraction(drawn(top=False, touching=True), reader) == "½"


def test_a_fraction_drawn_as_one_joined_mark_is_read_from_its_corners():
    crop = Image.new("L", (60, 52), 255)
    ImageDraw.Draw(crop).rectangle((10, 6, 50, 45), outline=0, width=3)  # wide, one mark

    assert read_fraction(crop, Reader({TOP: "11", BOTTOM: "44"})) == "¼"


@pytest.mark.parametrize(
    "crop",
    [
        Image.new("L", (40, 40), 255),  # nothing on it
        drawn(top=False, bottom=False),  # only a slash
        drawn(whole=True, top=False, bottom=False, slash=False),  # one tall narrow mark
    ],
)
def test_a_cut_out_that_isnt_a_fraction_gives_nothing_and_asks_nothing(crop):
    reader = Reader({TOP: "11", BOTTOM: "22", WHOLE: "33"})

    assert read_fraction(crop, reader) is None
    assert reader.asked == []


def test_a_cleanly_read_fraction_with_a_slash_is_left_to_the_first_read():
    crop = Image.new("L", (90, 52), 255)
    draw = ImageDraw.Draw(crop)
    for left in (6, 34, 62):  # "1", "/", "2" all full height, as in "1/2 tsp salt"
        draw.rectangle((left, 6, left + 8, 45), fill=0)

    assert read_fraction(crop, Reader({TOP: "11", BOTTOM: "22", WHOLE: "11"})) is None


# -------------------------
# With Tesseract
# -------------------------


def printed(whole: str | None, top: str, bottom: str) -> Image.Image:
    """A fraction printed with real digits: small ones either side of a slash."""
    big, small = ImageFont.load_default(size=64), ImageFont.load_default(size=30)
    crop = Image.new("L", (150, 80), 255)
    draw = ImageDraw.Draw(crop)
    left = 8
    if whole:
        draw.text((left, 6), whole, fill=0, font=big)
        left += 44
    draw.text((left, 6), top, fill=0, font=small)
    draw.line((left + 16, 64, left + 40, 14), fill=0, width=4)
    draw.text((left + 38, 38), bottom, fill=0, font=small)
    return crop


@pytest.mark.skipif(TESSERACT is None, reason="Tesseract isn't installed")
@pytest.mark.parametrize(
    ("whole", "top", "bottom", "expected"),
    [(None, "1", "4", "¼"), ("1", "1", "2", "1½"), (None, "2", "3", "⅔")],
)
def test_tesseract_reads_printed_fractions(whole, top, bottom, expected):
    reader = _Tesseract(TESSERACT).characters

    assert read_fraction(printed(whole, top, bottom), reader) == expected
