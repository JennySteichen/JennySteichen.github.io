"""
The helper process that opens the uploaded photos of one recipe and reads their text.

recipe_photo.read_photos starts it for each upload, and it ends when the photos are done:

    python -m astras_recipe_app.photo_reader [path to tesseract]

Uploaded files are opened **only here**, never in the web app. The memory a photo needs goes
back when the process ends, and a crash, a hang or a photo made to do harm stops this process
and not the site. It is started without the web app's environment, so it holds no secrets. On
Linux it also asks to be the first process stopped if memory runs out.

The photos, one for each page, arrive on standard input as `pack` puts them together. They are
read one after the other. The reply on standard output is one line of JSON, then, if they were
all read, one cleaned-up picture to keep (a JPEG, with the pages one above the other):

    {"pages": [{"text": "...", "title": "..."}]}   what each says, a blank line between blocks
                                      of text, and the line in the largest letters (or null)
    {"problem": "...", "page": 1}     why that page can't be used, in words for the person who
                                      uploaded it
    {"timed_out": true}               reading one took longer than READ_SECONDS

The photo kept is made from the picture alone, so it has no location or other hidden details
from the phone. This module imports little, so that it starts fast.
"""

import contextlib
import io
import json
import re
import sys
import time
from bisect import bisect_right
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import pytesseract
from PIL import Image, ImageOps, UnidentifiedImageError

from astras_recipe_app import fraction_reader, page_layout

MAX_SIDE_PIXELS = 3000  # a 12-megapixel phone photo is read as well at this size, and faster
MAX_PIXELS = 60_000_000  # more than any phone sends; a small file can claim to be enormous
READ_SECONDS = (
    25  # for Tesseract, for each photo; recipe_photo stops this whole process a little later
)
KEPT_QUALITY = 85
MIN_SURE = 35  # of 100: below this a line is more likely a picture or a smudge than words
SURE_OF_TURN = 4  # Tesseract's own scale: pages of text give 10 or more, pictures under 2
SURE_OF_TITLE = 60
TITLE_IS_LARGER = 1.45  # than the usual line; titles measured 1.5 to 1.8
MIN_LINES_FOR_TITLE = 4
MAX_TITLE_WORDS = 8
MIN_PAGE_WORDS = 12  # fewer than this and the photo is read again as it is
SECONDS_FOR_FRACTIONS = 3  # the closer read of amounts stops when less time than this is left
_WORD_RE = re.compile(r"[^\W\d_]{3,}")
NOT_A_PHOTO = "That file isn't a photo we can read. Use a JPEG or PNG photo."


class PhotoError(Exception):
    """The photo can't be used; the message says why in words for the person who uploaded it."""


class PhotoTimeoutError(Exception):
    """Reading the photo took too long."""


def open_photo(data: bytes) -> Image.Image:
    """The photo, upright, in grey and no larger than MAX_SIDE_PIXELS.

    Its size is checked before it is decoded, and a JPEG is decoded straight to grey (and
    smaller, if it is much too big), which takes a fraction of the memory.

    Raises:
        PhotoError: It isn't a whole JPEG or PNG photo, or it has too many pixels.
    """
    try:
        with Image.open(io.BytesIO(data), formats=("JPEG", "PNG")) as image:
            if image.width * image.height > MAX_PIXELS:
                raise PhotoError("That photo has too many pixels. Try a smaller one.")
            image.draft("L", (MAX_SIDE_PIXELS, MAX_SIDE_PIXELS))
            image.load()  # a cut-off file fails here, not later in the middle of reading it
            upright = ImageOps.exif_transpose(image)  # phones store photos turned, with a flag
            grey = upright.convert("L")
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as error:
        raise PhotoError(NOT_A_PHOTO) from error
    grey.thumbnail((MAX_SIDE_PIXELS, MAX_SIDE_PIXELS))
    return grey


@dataclass(frozen=True)
class PageText:
    """What a photo says: the text, with a blank line between blocks, and the title if one line
    is in clearly larger letters than the rest."""

    text: str
    title: str | None


@dataclass
class _Line:
    """One line of text as Tesseract found it."""

    top: int
    bottom: int
    words: list[str]
    heights: list[int]
    confidences: list[float]
    boxes: list[tuple[int, int, int, int]] = field(default_factory=list)  # left, top, right, bottom

    @property
    def text(self) -> str:
        return " ".join(self.words)

    @property
    def sure(self) -> float:
        """How sure Tesseract is of the line, from 0 to 100."""
        return sum(self.confidences) / len(self.confidences)

    @property
    def height(self) -> int:
        """The height of its middle word: a line that still bends is taller than its letters."""
        return sorted(self.heights)[len(self.heights) // 2]


class _Tesseract:
    """Tesseract, with one time limit for everything it is asked about a photo."""

    def __init__(self, command: str | None) -> None:
        self._give_up_at = time.monotonic() + READ_SECONDS
        if command:
            settings: Any = pytesseract.pytesseract  # its typed default is "tesseract"
            settings.tesseract_cmd = command

    def _ask(self, question: Callable[..., Any], photo: Image.Image, config: str) -> Any:
        """The answer to one question, such as pytesseract.image_to_data.

        Raises:
            PhotoError: Tesseract isn't set up.
            PhotoTimeoutError: The time is up.
            pytesseract.TesseractError: Tesseract failed.
        """
        left = self._give_up_at - time.monotonic()
        if left <= 0:
            raise PhotoTimeoutError
        try:
            return question(photo, config=config, timeout=left, output_type=pytesseract.Output.DICT)
        except pytesseract.TesseractNotFoundError as error:
            raise PhotoError(
                "Reading photos isn't set up here. You can still type the recipe in."
            ) from error
        except pytesseract.TesseractError:
            raise
        except RuntimeError as error:  # how pytesseract says it ran out of time
            raise PhotoTimeoutError from error

    def turn(self, photo: Image.Image) -> int:
        """How far the photo must be turned clockwise to be upright: 0, 90, 180 or 270."""
        try:
            found = self._ask(pytesseract.image_to_osd, photo, "--dpi 300")
        except pytesseract.TesseractError:
            return 0  # too little text to tell
        return found["rotate"] if found["orientation_conf"] >= SURE_OF_TURN else 0

    def time_left(self) -> float:
        return self._give_up_at - time.monotonic()

    def characters(self, picture: Image.Image, allowed: str, single: bool = False) -> str:
        """The characters on the picture's one line, or its one character when `single`, of
        those allowed; "" when Tesseract fails.

        Raises:
            PhotoError: Tesseract isn't set up.
            PhotoTimeoutError: The time is up.
        """
        layout = 10 if single else 7  # one character, or one line
        config = f"--psm {layout} -c tessedit_char_whitelist={allowed}"
        try:
            found = self._ask(pytesseract.image_to_string, picture, config)
        except pytesseract.TesseractError:
            return ""
        return found["text"].strip()

    def lines(self, photo: Image.Image, config: str) -> list[list[_Line]]:
        """The lines of text, in the blocks Tesseract sees; those it can't make out are left out.

        Raises:
            PhotoError: Tesseract isn't set up, or failed.
            PhotoTimeoutError: The time is up.
        """
        try:
            found = self._ask(pytesseract.image_to_data, photo, config)
        except pytesseract.TesseractError as error:
            raise PhotoError("That photo couldn't be read. Try another one.") from error
        lines: dict[tuple[int, int, int], _Line] = {}
        for i, word in enumerate(found["text"]):
            if not word.strip():
                continue
            key = (found["block_num"][i], found["par_num"][i], found["line_num"][i])
            top, bottom = found["top"][i], found["top"][i] + found["height"][i]
            line = lines.setdefault(key, _Line(top, bottom, [], [], []))
            line.top, line.bottom = min(line.top, top), max(line.bottom, bottom)
            line.words.append(word)
            line.heights.append(bottom - top)
            line.confidences.append(float(found["conf"][i]))
            line.boxes.append((found["left"][i], top, found["left"][i] + found["width"][i], bottom))
        blocks: dict[int, list[_Line]] = {}
        for (block, _, _), line in lines.items():
            if line.sure >= MIN_SURE and any(c.isalnum() for c in line.text):
                blocks.setdefault(block, []).append(line)
        return list(blocks.values())


def _could_be_title(line: _Line) -> bool:
    return (
        line.sure >= SURE_OF_TITLE
        and len(line.words) <= MAX_TITLE_WORDS
        and bool(_WORD_RE.search(line.text))
        and not line.text.endswith((".", ","))
    )


def _find_title(blocks: list[list[_Line]]) -> str | None:
    """The line in clearly the largest letters, with the next one if it is as large."""
    heights = sorted(line.height for block in blocks for line in block)
    if len(heights) < MIN_LINES_FOR_TITLE:
        return None
    usual = heights[len(heights) // 2]
    best: list[_Line] = []
    for block in blocks:
        for i, line in enumerate(block):
            tallest = best[0].height if best else usual * TITLE_IS_LARGER
            if line.height < tallest or not _could_be_title(line):
                continue
            after = block[i + 1 : i + 2]
            same = [x for x in after if _could_be_title(x) and x.height > line.height * 0.8]
            best = [line, *same]
    return " ".join(line.text for line in best) or None


def _read_fractions(tesseract: _Tesseract, image: Image.Image, blocks: list[list[_Line]]) -> None:
    """Read again, closer, the amounts Tesseract couldn't make out (fraction_reader.py), and
    put right those that are then clear. Stops when time is short: what was read stays."""
    looks = 0
    for line in (line for block in blocks for line in block):
        for i, word in enumerate(line.words):
            after = line.words[i + 1] if i + 1 < len(line.words) else ""
            if not fraction_reader.needs_second_look(word, after, i == 0):
                continue
            looks += 1
            if looks > fraction_reader.MAX_LOOKS:
                return
            if tesseract.time_left() < SECONDS_FOR_FRACTIONS:
                return
            left, top, right, bottom = line.boxes[i]
            pad = max(3, line.height // 5)  # a little paper around it, by the line's letters
            area = (max(0, left - pad), max(0, top - pad), right + pad, bottom + pad)
            crop = image.crop(  # inside the image: outside it, PIL fills in black
                (*area[:2], min(image.width, area[2]), min(image.height, area[3]))
            )
            try:
                amount = fraction_reader.read_fraction(crop, tesseract.characters)
            except PhotoTimeoutError:
                return
            if amount:
                line.words[i] = fraction_reader.with_amount(word, amount)


def _count_words(blocks: list[list[_Line]]) -> int:
    return sum(len(_WORD_RE.findall(line.text)) for block in blocks for line in block)


def read_page(photo: Image.Image, tesseract_cmd: str | None = None) -> tuple[Image.Image, PageText]:
    """The photo the right way up, and what it says.

    The page is laid out flat first (page_layout.py). A photo that doesn't look like a page is
    read as it is.

    Args:
        photo: The photo from `open_photo`.
        tesseract_cmd: Where Tesseract is installed, or None to find it on the PATH.

    Raises:
        PhotoError: Tesseract isn't set up, or failed.
        PhotoTimeoutError: It took longer than READ_SECONDS.
    """
    tesseract = _Tesseract(tesseract_cmd)
    ink = page_layout.even_ink(photo)  # shadows hide which way up it is
    turn = tesseract.turn(ImageOps.invert(ImageOps.autocontrast(ink)))
    if turn:
        photo = photo.rotate(-turn, expand=True)

    blocks: list[list[_Line]] = []
    read_from = photo
    sheet = page_layout.lay_out(photo)
    if sheet:
        read_from = sheet.image
        found = tesseract.lines(sheet.image, "--psm 4")  # one column of text
        by_block: dict[int, list[_Line]] = {}
        for line in sorted((line for block in found for line in block), key=lambda x: x.top):
            middle = (line.top + line.bottom) / 2
            by_block.setdefault(bisect_right(sheet.block_tops, middle), []).append(line)
        blocks = list(by_block.values())
    if _count_words(blocks) < MIN_PAGE_WORDS:
        flat = ImageOps.autocontrast(photo)
        plain = tesseract.lines(flat, "")
        if _count_words(plain) > _count_words(blocks):
            blocks, read_from = plain, flat
    _read_fractions(tesseract, read_from, blocks)
    text = "\n\n".join("\n".join(line.text for line in block) for block in blocks)
    return photo, PageText(text, _find_title(blocks))


def kept_copy(photos: list[Image.Image]) -> bytes:
    """The photos as the one JPEG to keep beside the recipe, the first page at the top."""
    width, height = max(photo.width for photo in photos), sum(photo.height for photo in photos)
    picture = Image.new("L", (width, height), 255)
    top = 0
    for photo in photos:
        picture.paste(photo, (0, top))
        top += photo.height
    buffer = io.BytesIO()
    picture.save(buffer, "JPEG", quality=KEPT_QUALITY)
    return buffer.getvalue()


def pack(photos: Sequence[bytes]) -> bytes:
    """The photos as one piece for standard input: each with its length in front."""
    return b"".join(len(data).to_bytes(4) + data for data in photos)


def unpack(packed: bytes) -> list[bytes]:
    """The photos that `pack` put together."""
    photos = []
    while packed:
        end = 4 + int.from_bytes(packed[:4])
        photos.append(packed[4:end])
        packed = packed[end:]
    return photos


def reply_to(photos: Sequence[bytes], tesseract_cmd: str | None = None) -> bytes:
    """The helper's whole reply for the photos of one recipe (see the module docstring)."""
    kept = b""
    pages: list[PageText] = []
    upright: list[Image.Image] = []
    try:
        for data in photos:
            photo, page = read_page(open_photo(data), tesseract_cmd)
            upright.append(photo)
            pages.append(page)
        reply: dict[str, Any] = {"pages": [asdict(page) for page in pages]}
        kept = kept_copy(upright)
    except PhotoError as error:
        reply = {"problem": str(error), "page": len(pages) + 1}
    except PhotoTimeoutError:
        reply = {"timed_out": True}
    return json.dumps(reply).encode() + b"\n" + kept


def _be_stopped_first() -> None:
    """Ask Linux to stop this process, not the web app, if memory runs out."""
    setting = Path("/proc/self/oom_score_adj")
    if setting.exists():
        with contextlib.suppress(OSError):  # only a precaution: read the photo without it
            setting.write_text("1000", encoding="ascii")


def main(argv: list[str] | None = None) -> int:
    """Read the photos from standard input and write the reply. Returns the exit code."""
    arguments = sys.argv[1:] if argv is None else argv
    _be_stopped_first()
    reply = reply_to(unpack(sys.stdin.buffer.read()), arguments[0] if arguments else None)
    sys.stdout.buffer.write(reply)
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
