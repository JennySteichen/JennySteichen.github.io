"""
Turning a photo of a recipe into a draft recipe.

A person photographs a cookbook page or a recipe card on their phone and uploads it. The
photo is read with Tesseract (OCR), the text is split into a title, ingredients and
steps by the same code that reads recipe files, and the result is a *draft*: private,
owned by the person, and opened in the edit form next to the photo. OCR of a phone photo
is often rough, so the draft is a starting point and the edit form is the fix, never a
dead end.

This is the web app's reader. `recipe_ingest.read_image` is the command-line one: it
reads a file path and the global config, so it can't be used for an upload.
"""

import io
import re
from pathlib import Path
from typing import Any

import pytesseract
from PIL import Image, ImageOps, UnidentifiedImageError

from astras_recipe_app.recipe_ingest import (
    clean_lines,
    generate_id,
    parse_recipe_block,
    starts_with_quantity,
)
from astras_recipe_app.schema_validator import validate_recipe

MAX_PHOTO_BYTES = 15 * 1024 * 1024
MAX_SIDE_PIXELS = 3000  # a 12-megapixel phone photo is read as well at this size, and faster
EXTENSIONS = {"JPEG": ".jpg", "PNG": ".png"}
MEDIA_TYPES = {".jpg": "image/jpeg", ".png": "image/png"}
UNTITLED = "Recipe from a photo"

_LETTER_RE = re.compile(r"[^\W\d_]")


class PhotoError(Exception):
    """The photo can't be used; the message says why in words for the person who uploaded it."""


def photo_extension(data: bytes) -> str:
    """The file extension for an uploaded photo (`.jpg` or `.png`), after checking it is one.

    Raises:
        PhotoError: The upload is empty, too large, not an image, or not a JPEG or PNG.
    """
    if not data:
        raise PhotoError("Choose a photo first.")
    if len(data) > MAX_PHOTO_BYTES:
        raise PhotoError(
            f"That photo is too large (the limit is {MAX_PHOTO_BYTES // (1024 * 1024)} MB). "
            "Try a smaller one."
        )
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.load()  # a cut-off file fails here, not later in the middle of reading it
            extension = EXTENSIONS.get(image.format or "")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        raise PhotoError("That file isn't a photo we can read. Use a JPEG or PNG photo.") from error
    if extension is None:
        raise PhotoError("Use a JPEG or PNG photo.")
    return extension


def _prepare(data: bytes) -> Image.Image:
    """The photo turned upright, in grey, with its contrast stretched and at a size OCR likes."""
    with Image.open(io.BytesIO(data)) as image:
        upright = ImageOps.exif_transpose(image)  # phones store "rotated" photos with a flag
        grey = ImageOps.autocontrast(upright.convert("L"))
    grey.thumbnail((MAX_SIDE_PIXELS, MAX_SIDE_PIXELS))
    return grey


def ocr_photo(data: bytes, tesseract_cmd: str | None = None) -> str:
    """Read the text in a photo.

    Args:
        data: The uploaded file's bytes.
        tesseract_cmd: Where Tesseract is installed (`paths.tesseract`), or None to find it
            on the PATH.

    Returns:
        The text, with line breaks as in the photo.

    Raises:
        PhotoError: The photo is unusable, Tesseract isn't set up, or no text was found.
    """
    photo_extension(data)
    if tesseract_cmd:
        settings: Any = pytesseract.pytesseract  # its typed default is the literal "tesseract"
        settings.tesseract_cmd = tesseract_cmd
    try:
        text = pytesseract.image_to_string(_prepare(data))
    except pytesseract.TesseractNotFoundError as error:
        raise PhotoError(
            "Reading photos isn't set up on this computer. You can still add the recipe by hand."
        ) from error
    except pytesseract.TesseractError as error:
        raise PhotoError("That photo couldn't be read. Try another one.") from error
    if not _LETTER_RE.search(text):
        raise PhotoError(
            "We couldn't find any writing in that photo. Try again closer, straight on and in "
            "good light."
        )
    return text


def draft_from_text(text: str, section: str, contributor: str) -> dict:
    """A draft recipe from the text read from a photo.

    The whole photo is one recipe: the first line is the title unless it starts with an
    amount, in which case the recipe is called "Recipe from a photo" until its owner names it.
    What the reader couldn't sort into ingredients and steps stays empty for the edit form.

    Args:
        text: The text the OCR returned.
        section: The section (meal type) to file the recipe under.
        contributor: The name credited, the person who uploaded it.

    Returns:
        A recipe dict that fits the schema, with a new id; its source is "photo upload".

    Raises:
        PhotoError: Nothing readable was left after cleaning the text.
    """
    lines = clean_lines(text)
    if not lines:
        raise PhotoError("We couldn't find any writing in that photo.")
    if starts_with_quantity(lines[0]):
        lines = [UNTITLED, *lines]
    recipe = parse_recipe_block(lines, section, Path("photo.jpg"), "photo upload", None)
    recipe["id"] = generate_id(recipe["title"])
    recipe["contributor"] = contributor
    problems = validate_recipe(recipe)
    if problems:  # a bug, not the person's fault; still never lose the upload
        raise PhotoError("That photo couldn't be turned into a recipe. You can add it by hand.")
    return recipe
