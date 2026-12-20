"""Tests for laying a photographed page out flat (page_layout.py), on pages drawn here."""

import os
import shutil

import pytest
from PIL import Image, ImageDraw, ImageFont

from astras_recipe_app.page_layout import (
    Block,
    Box,
    Run,
    even_ink,
    find_bend,
    find_blocks,
    lay_out,
    reading_order,
    split_wrapped,
)
from astras_recipe_app.photo_reader import read_page

TESSERACT = os.environ.get("TESSERACT_PATH") or shutil.which("tesseract")
LEFT = ["2 cups whole milk", "3 tablespoons cocoa", "1 teaspoon sugar", "1 pinch of salt"]
RIGHT = [
    "Heat the milk in a small pot",
    "until it is steaming hot.",
    "Whisk in the cocoa powder",
    "and the sugar, then serve.",
]


def draw_page(size=(1600, 900)):
    """A cookbook page: a title over a narrow left column and a wider right one."""
    page = Image.new("L", size, 235)
    draw = ImageDraw.Draw(page)
    draw.text((100, 60), "Homemade Cocoa", fill=20, font=ImageFont.load_default(size=80))
    font = ImageFont.load_default(size=40)
    for x, lines in ((100, LEFT), (750, RIGHT)):
        for i, line in enumerate(lines):
            draw.text((x, 260 + 60 * i), line, fill=20, font=font)
    return page


def curve(page, depth):
    """The page as it looks in an open book: every line sags by `depth` in the middle."""
    width, height = page.size
    mesh = []
    for i in range(40):
        x0, x1 = width * i // 40, width * (i + 1) // 40
        d0, d1 = (4 * depth * (x / width) * (1 - x / width) for x in (x0, x1))
        quad = (x0, -d0, x0, height - d0, x1, height - d1, x1, -d1)
        mesh.append(((x0, 0, x1, height), quad))
    return page.transform(
        page.size, Image.Transform.MESH, mesh, Image.Resampling.BILINEAR, fillcolor=235
    )


def block(left, top, right, bottom):
    return Block([Run(y, left, right) for y in range(top, bottom)], Box(left, top, right, bottom))


def test_a_shadow_is_not_ink():
    shadow = Image.linear_gradient("L").resize((800, 800)).point(lambda value: 120 + value // 3)
    ImageDraw.Draw(shadow).rectangle((400, 400, 410, 440), fill=20)

    ink = even_ink(shadow)

    pixels = ink.tobytes()
    assert pixels[420 * 800 + 405] > 100
    assert pixels[420 * 800 + 100] < 28


def test_the_columns_and_the_title_are_separate_blocks():
    blocks, letter = find_blocks(even_ink(draw_page()))

    assert letter > 0
    ordered = reading_order(blocks, letter)
    assert len(ordered) == 3
    title, left, right = (found.box for found in ordered)
    assert title.bottom <= left.top
    assert left.right <= right.left


def test_a_cut_off_column_of_the_next_page_is_left_out():
    page = draw_page()
    font = ImageFont.load_default(size=40)
    for i in range(4):
        ImageDraw.Draw(page).text((1500, 260 + 60 * i), "then mix", fill=20, font=font)

    blocks, _ = find_blocks(even_ink(page))

    assert len(blocks) == 3


def test_a_line_over_both_columns_is_read_before_them():
    over = block(0, 0, 100, 10)
    left, left_below, right = block(0, 30, 40, 50), block(0, 70, 40, 90), block(60, 30, 100, 90)
    under = block(0, 110, 100, 120)

    ordered = reading_order([right, under, left_below, over, left], 4)

    assert ordered == [over, left, left_below, right, under]


def test_a_block_that_wraps_round_another_is_cut():
    wide = block(0, 0, 100, 20)
    down = block(0, 20, 40, 80)
    wrapped = Block(wide.runs + down.runs, Box(0, 0, 100, 80))
    inner = block(55, 25, 100, 80)

    pieces = split_wrapped([wrapped, inner], 4)

    assert len(pieces) == 3
    assert inner in pieces


def test_the_bend_of_slanted_lines_is_found():
    ink = Image.new("L", (300, 120), 0)
    draw = ImageDraw.Draw(ink)
    for y in (20, 50, 80):
        draw.line((0, y, 299, y + 15), fill=255, width=4)

    drop, _ = find_bend(ink).drop(1.0)

    assert drop == pytest.approx(15, abs=3)


@pytest.mark.parametrize("value", [0, 128, 255])
def test_a_photo_without_text_gives_no_sheet(value):
    assert lay_out(Image.new("L", (600, 400), value)) is None


def test_the_blocks_are_stacked_in_one_column():
    sheet = lay_out(draw_page())

    assert sheet is not None
    assert len(sheet.block_tops) == 3
    assert sheet.block_tops == sorted(sheet.block_tops)
    assert sheet.image.width < 1600


@pytest.mark.skipif(TESSERACT is None, reason="Tesseract is not installed")
@pytest.mark.parametrize("depth", [0, 60])
def test_real_tesseract_reads_two_columns_one_after_the_other(depth):
    _, page = read_page(curve(draw_page(), depth), TESSERACT)

    assert page.title == "Homemade Cocoa"
    blocks = page.text.split("\n\n")
    assert blocks == ["Homemade Cocoa", "\n".join(LEFT), "\n".join(RIGHT)]
