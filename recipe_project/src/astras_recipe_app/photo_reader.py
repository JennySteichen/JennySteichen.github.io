"""
The helper process that opens one uploaded photo and reads its text.

recipe_photo.read_photo starts it for each photo, and it ends when the photo is done:

    python -m astras_recipe_app.photo_reader [path to tesseract]

Uploaded files are opened **only here**, never in the web app. The memory a photo needs goes
back when the process ends, and a crash, a hang or a photo made to do harm stops this process
and not the site. It is started without the web app's environment, so it holds no secrets. On
Linux it also asks to be the first process stopped if memory runs out.

The photo arrives on standard input. The reply on standard output is one line of JSON, then,
if the photo was read, the cleaned-up photo to keep (a JPEG):

    {"text": "..."}       what it says
    {"problem": "..."}    why it can't be used, in words for the person who uploaded it
    {"timed_out": true}   reading took longer than READ_SECONDS

The photo kept is made from the picture alone, so it has no location or other hidden details
from the phone. This module imports little, so that it starts fast.
"""

import contextlib
import io
import json
import sys
from pathlib import Path
from typing import Any

import pytesseract
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_SIDE_PIXELS = 3000  # a 12-megapixel phone photo is read as well at this size, and faster
MAX_PIXELS = 60_000_000  # more than any phone sends; a small file can claim to be enormous
READ_SECONDS = 25  # for Tesseract; recipe_photo stops this whole process a little later
KEPT_QUALITY = 85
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


def read_text(photo: Image.Image, tesseract_cmd: str | None = None) -> str:
    """The text in a photo from `open_photo`, with line breaks as in the photo.

    Args:
        photo: The photo.
        tesseract_cmd: Where Tesseract is installed, or None to find it on the PATH.

    Raises:
        PhotoError: Tesseract isn't set up, or failed.
        PhotoTimeoutError: It took longer than READ_SECONDS.
    """
    if tesseract_cmd:
        settings: Any = pytesseract.pytesseract  # its typed default is the literal "tesseract"
        settings.tesseract_cmd = tesseract_cmd
    try:
        return pytesseract.image_to_string(ImageOps.autocontrast(photo), timeout=READ_SECONDS)
    except pytesseract.TesseractNotFoundError as error:
        raise PhotoError(
            "Reading photos isn't set up here. You can still type the recipe in."
        ) from error
    except pytesseract.TesseractError as error:
        raise PhotoError("That photo couldn't be read. Try another one.") from error
    except RuntimeError as error:  # how pytesseract says it ran out of time
        raise PhotoTimeoutError from error


def kept_copy(photo: Image.Image) -> bytes:
    """The photo as the JPEG to keep beside the recipe."""
    buffer = io.BytesIO()
    photo.info.clear()
    photo.save(buffer, "JPEG", quality=KEPT_QUALITY)
    return buffer.getvalue()


def reply_to(data: bytes, tesseract_cmd: str | None = None) -> bytes:
    """The helper's whole reply for one photo (see the module docstring)."""
    kept = b""
    try:
        photo = open_photo(data)
        reply: dict[str, Any] = {"text": read_text(photo, tesseract_cmd)}
        kept = kept_copy(photo)
    except PhotoError as error:
        reply = {"problem": str(error)}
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
    """Read one photo from standard input and write the reply. Returns the exit code."""
    arguments = sys.argv[1:] if argv is None else argv
    _be_stopped_first()
    reply = reply_to(sys.stdin.buffer.read(), arguments[0] if arguments else None)
    sys.stdout.buffer.write(reply)
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
