"""
A second, closer read of the amounts Tesseract couldn't make out, such as ¼ and 1½.

Tesseract's English model barely knows the fraction characters. It finds where they are, but
reads ½ as "¥", "Y%" or "¥Y2", ¼ as "%" or "¥,", and 1½ as "1%" or "1/2". So photo_reader cuts
each such word out of the page and gives it here. A printed fraction is a small digit at the
top left, a slash, and a small digit at the bottom right, sometimes after a whole number:

    1. Find the marks in the cut-out (groups of joined dark pixels).
    2. Sort them: full-height marks left of the fraction are the whole number; the small ones
       above the middle are the top digit, those below it the bottom digit. When the digits
       touch the slash, or the whole fraction is one joined mark, its corners are used.
    3. Read each digit alone, enlarged and in black and white, allowing only the digits that
       can be there (TOP_DIGITS, BOTTOM_DIGITS), at a few sizes at once; most must agree.

Only a fraction a recipe uses (½, ⅓, ⅔, ¼, ¾, ⅛, ⅜, ⅝) is given back, and nothing when
any part can't be read. A gap is shown as "?" and the edit form asks for it, while a wrong
amount would look right.

Measured on 8 test photos (2026-12-21): 18 of the 22 printed fractions read, against 4
before, and no wrong amounts. Handwriting isn't read.
"""

import re
from collections.abc import Callable

from PIL import Image, ImageOps

# Reads a picture, allowing only the characters given: as one line of characters, or with
# single=True as one character. photo_reader gives Tesseract.
ReadDigit = Callable[[Image.Image, str, bool], str]

GLYPHS = {
    "1/2": "½",
    "1/3": "⅓",
    "2/3": "⅔",
    "1/4": "¼",
    "3/4": "¾",
    "1/8": "⅛",
    "3/8": "⅜",
    "5/8": "⅝",
}
# The digits allowed when each is read, as measured: Tesseract's answer changes with them
# (6 and no 7 read best). A pair that isn't a fraction, such as 1/6, gives nothing.
TOP_DIGITS = "1235"
BOTTOM_DIGITS = "23468"
WHOLE_DIGITS = "123456789"
# (height, border) in pixels of the enlarged digit. One read alone comes back empty at some
# sizes, and could be wrong, so the digit is shown at each size side by side, read in one go
# (one Tesseract call, which takes most of its time starting up), and most must agree. A thin
# "1" is sometimes left out of the row; then each size is read alone until two agree.
DIGIT_SIZES = ((80, 30), (60, 16), (100, 40), (80, 16))
MIN_AGREEING = 2
INK = 128  # of 255: darker is ink, in the cut-out after its contrast is stretched
DIGIT_INK = 140  # the same, for the enlarged digit
FULL_HEIGHT = 0.8  # of the tallest mark: a whole number or the slash, not a small digit
MIN_MARK_PIXELS = 4  # smaller is a speck
JOINED_WIDTH = 0.9  # of its height: one mark this wide is a whole fraction, not a digit
MAX_HYPHEN_HEIGHT = 0.3  # of the tallest mark
MAX_LOOKS = 40  # words looked at again on one page, so a page of oddities stays quick

_UNIT_RE = re.compile(
    r"^(?:cups?|c\.?|teaspoons?|tsps?\.?|tablespoons?|tbsps?\.?|t\.|T\.|inch(?:es)?|small"
    r"|medium|large|pounds?|lbs?\.?|ounces?|oz\.?|cloves?|cans?|sticks?)(?![A-Za-z])"
)
_SINGULAR_RE = re.compile(r"^(?:cup|teaspoon|tablespoon)\b")
_MARKS_RE = re.compile(r"[¥%»«*'\"‘’“”]")
_NUMBER_RE = re.compile(r"^\d+(?:/\d+)?$")
_AMOUNT_LIKE_RE = re.compile(r"^\d?[YV/\d][^a-z]*$")
_INCH_RE = re.compile(r"-inch", re.IGNORECASE)

Mark = tuple[int, int, int, int]  # left, top, right, bottom


def _amount_part(word: str) -> str:
    """The word without "-inch..." after it: "1%-inch-long" -> "1%"."""
    return _INCH_RE.split(word, maxsplit=1)[0]


def needs_second_look(word: str, after: str, first: bool) -> bool:
    """True when the word is where an amount belongs but isn't one Tesseract read cleanly.

    Args:
        word: The word as read, such as "¥," or "1%-inch-long".
        after: The next word on the line, or "".
        first: The word starts its line.
    """
    head = _amount_part(word)
    if not head or sum(c.islower() for c in head) >= 2:
        return False  # a word, such as "it’s"
    before_unit = bool(_UNIT_RE.match(after))
    if _NUMBER_RE.match(head):
        # "1/2" may have been 1½, and "4 cup" was a fraction ("4 cups" if it were four).
        return "/" in head or (head != "1" and bool(_SINGULAR_RE.match(after)))
    if _MARKS_RE.search(head):
        return True
    if first and before_unit and len(head) <= 3:
        return True  # "Ve c. butter"
    return (before_unit or bool(_INCH_RE.search(word))) and bool(_AMOUNT_LIKE_RE.match(head))


def with_amount(word: str, amount: str) -> str:
    """The word with its amount put right, keeping "-inch..." after it."""
    found = _INCH_RE.search(word)
    return amount + (word[found.start() :] if found else "")


def digit_picture(crop: Image.Image, height: int, border: int) -> Image.Image:
    """One digit as Tesseract reads it best: enlarged, black and white, with a white border."""
    scale = max(1, height // max(1, crop.height))
    big = crop.resize((crop.width * scale, crop.height * scale), Image.Resampling.LANCZOS)
    big = ImageOps.autocontrast(big).point(lambda v: 255 if v > DIGIT_INK else 0)
    return ImageOps.expand(big, border, fill=255)


def digit_row(crop: Image.Image) -> Image.Image:
    """The digit at each of DIGIT_SIZES, side by side on white."""
    pictures = [digit_picture(crop, height, border) for height, border in DIGIT_SIZES]
    row = Image.new("L", (sum(p.width for p in pictures), max(p.height for p in pictures)), 255)
    left = 0
    for picture in pictures:
        row.paste(picture, (left, (row.height - picture.height) // 2))
        left += picture.width
    return row


def _digit(crop: Image.Image, allowed: str, read_digit: ReadDigit) -> str:
    """The digit most of the reads agree on, or "" when they don't."""
    found = [c for c in read_digit(digit_row(crop), allowed, False) if c in allowed]
    if len(found) < MIN_AGREEING:
        return _digit_alone(crop, allowed, read_digit)
    counts = sorted(((found.count(c), c) for c in set(found)), reverse=True)
    if counts[0][0] < MIN_AGREEING or (len(counts) > 1 and counts[1][0] == counts[0][0]):
        return ""  # as many say something else
    return counts[0][1]


def _digit_alone(crop: Image.Image, allowed: str, read_digit: ReadDigit) -> str:
    """The digit two reads of it alone, at different sizes, agree on; or ""."""
    seen: list[str] = []
    for height, border in DIGIT_SIZES:
        found = read_digit(digit_picture(crop, height, border), allowed, True)[:1]
        if found and found in seen:
            return found
        seen.append(found)
    return ""


def _marks(crop: Image.Image) -> list[Mark]:
    """The box of each group of joined ink pixels, specks left out."""
    grey = ImageOps.autocontrast(crop.convert("L"))
    width, height = grey.size
    data = grey.tobytes()
    ink = bytearray(1 if value < INK else 0 for value in data)
    found = []
    for start in range(width * height):
        if not ink[start]:
            continue
        ink[start] = 0
        stack, count = [start], 0
        left, top, right, bottom = width, height, -1, -1
        while stack:
            at = stack.pop()
            y, x = divmod(at, width)
            count += 1
            left, top, right, bottom = min(left, x), min(top, y), max(right, x), max(bottom, y)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    ny, nx = y + dy, x + dx
                    if 0 <= ny < height and 0 <= nx < width and ink[ny * width + nx]:
                        ink[ny * width + nx] = 0
                        stack.append(ny * width + nx)
        if count >= MIN_MARK_PIXELS:
            found.append((left, top, right + 1, bottom + 1))
    return found


def _box(marks: list[Mark]) -> Mark:
    return (
        min(m[0] for m in marks),
        min(m[1] for m in marks),
        max(m[2] for m in marks),
        max(m[3] for m in marks),
    )


def _height(mark: Mark) -> int:
    return mark[3] - mark[1]


def _before_hyphen(marks: list[Mark]) -> list[Mark]:
    """The marks left of a hyphen ("1½-inch"), or all of them when there is none."""
    tallest = max(_height(m) for m in marks)
    hyphens = [
        m
        for m in marks
        if _height(m) <= MAX_HYPHEN_HEIGHT * tallest and (m[2] - m[0]) >= 1.5 * _height(m)
    ]
    if not hyphens:
        return marks
    cut = min(m[0] for m in hyphens)
    return [m for m in marks if m[2] <= cut]


def _parts(marks: list[Mark]) -> tuple[list[Mark], Mark, Mark] | None:
    """(whole number's marks, top digit's box, bottom digit's box), or None if it doesn't
    look like a fraction."""
    tallest = max(_height(m) for m in marks)
    middle = (min(m[1] for m in marks) + max(m[3] for m in marks)) / 2
    talls = sorted((m for m in marks if _height(m) >= FULL_HEIGHT * tallest), key=lambda m: m[0])
    small = [m for m in marks if _height(m) < FULL_HEIGHT * tallest]
    top = [m for m in small if (m[1] + m[3]) / 2 < middle]
    bottom = [m for m in small if (m[1] + m[3]) / 2 >= middle]
    if top or bottom:
        start = min(m[0] for m in top or bottom)
        whole = [m for m in talls if m[2] <= start + 2]
        slashes = [m for m in talls if m not in whole]
        if not slashes:
            return None
        left, up, right, down = slashes[0]
        centre = (left + right) // 2
        top_box = _box(top) if top else (left, up, centre + 1, int(middle))  # touching it
        bottom_box = _box(bottom) if bottom else (centre, int(middle), right, down)
        return whole, top_box, bottom_box
    joined = max(talls, key=lambda m: m[2] - m[0])
    if (joined[2] - joined[0]) < JOINED_WIDTH * _height(joined):
        return None  # a digit or a slash, as in a cleanly read "1/2"
    left, up, right, down = joined
    centre_x, centre_y = (left + right) // 2, (up + down) // 2
    whole = [m for m in talls if m[2] <= left + 1]
    return whole, (left, up, centre_x + 1, centre_y + 1), (centre_x, centre_y, right, down)


def read_fraction(crop: Image.Image, read_digit: ReadDigit) -> str | None:
    """The amount in a cut-out of one word, such as "¼" or "1½"; None unless every part of it
    was read and it is a fraction recipes use.

    Args:
        crop: The word cut out of the page, grey, with a little paper around it.
        read_digit: Reads one character (photo_reader gives Tesseract).
    """
    marks = _marks(crop)
    if not marks:
        return None
    marks = _before_hyphen(marks)
    parts = _parts(marks) if marks else None
    if parts is None:
        return None
    whole, top_box, bottom_box = parts
    top = _digit(crop.crop(top_box), TOP_DIGITS, read_digit)
    bottom = _digit(crop.crop(bottom_box), BOTTOM_DIGITS, read_digit) if top else ""
    glyph = GLYPHS.get(f"{top}/{bottom}")
    if glyph is None:
        return None
    if not whole:
        return glyph
    number = _digit(crop.crop(_box(whole)), WHOLE_DIGITS, read_digit)
    return f"{number}{glyph}" if number else None  # "½" for 1½ would be wrong, not a gap
