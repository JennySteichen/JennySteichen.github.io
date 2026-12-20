"""
Turning a photo of a recipe into a draft recipe.

A person photographs a cookbook page or a recipe card on their phone and uploads it. The
photo is read with Tesseract (OCR), the text is split into a title, ingredients and
steps by the same code that reads recipe files, and the result is a *draft*: private,
owned by the person, and opened in the edit form next to the photo. OCR of a phone photo
is often rough, so the draft is a starting point and the edit form is the fix, never a
dead end.

The photo itself is opened and read in a separate helper process with a time limit
(photo_reader.py), never in the web app. photo_queue.py decides whose turn it is.

This is the web app's reader. `recipe_ingest.read_image` is the command-line one: it
reads a file path and the global config, so it can't be used for an upload.
"""

import contextlib
import json
import logging
import os
import re
import signal
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from astras_recipe_app.page_sorting import sort_page
from astras_recipe_app.photo_reader import NOT_A_PHOTO, PhotoError, PhotoTimeoutError
from astras_recipe_app.recipe_ingest import (
    clean_lines,
    compute_content_hash,
    generate_id,
    parse_recipe_block,
)
from astras_recipe_app.schema_validator import validate_recipe

__all__ = ["PhotoError", "PhotoPage", "PhotoTimeoutError", "draft_from_text", "read_photo"]

logger = logging.getLogger(__name__)

MAX_PHOTO_BYTES = 15 * 1024 * 1024
MEDIA_TYPES = {".jpg": "image/jpeg", ".png": "image/png"}  # older uploads may be PNG
UNTITLED = "Recipe from a photo"
HELPER_SECONDS = 30.0  # the helper gives up by itself at 25; this stops one that hangs
HELPER_COMMAND = (sys.executable, "-I", "-m", "astras_recipe_app.photo_reader")
# All the helper may see of this process's environment: never the sign-in secrets.
HELPER_ENVIRONMENT = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "LANG", "TESSDATA_PREFIX")

_JPEG_START = b"\xff\xd8\xff"
_PNG_START = b"\x89PNG\r\n\x1a\n"
_LETTER_RE = re.compile(r"[^\W\d_]")


@dataclass(frozen=True)
class PhotoPage:
    """A photo that was read: its text, with a blank line between blocks, the cleaned-up JPEG
    to keep, and the line in the largest letters if there was one."""

    text: str
    jpeg: bytes
    title: str | None = None


def check_upload(size: int, start: bytes) -> None:
    """Refuse an upload that can't be a usable photo, from its size and first bytes alone.

    Raises:
        PhotoError: It is empty, too large, or not a JPEG or PNG.
    """
    if not size:
        raise PhotoError("Choose a photo first.")
    if size > MAX_PHOTO_BYTES:
        raise PhotoError(
            f"That photo is too large (the limit is {MAX_PHOTO_BYTES // (1024 * 1024)} MB). "
            "Try a smaller one."
        )
    if not start.startswith((_JPEG_START, _PNG_START)):
        raise PhotoError(NOT_A_PHOTO)


def _stop(helper: subprocess.Popen[bytes]) -> None:
    """Stop the helper and the Tesseract it started."""
    if sys.platform == "win32":
        helper.kill()
    else:
        with contextlib.suppress(ProcessLookupError):  # it ended by itself just now
            os.killpg(helper.pid, signal.SIGKILL)  # it was started as its own group's leader
    helper.communicate()


def _ask_helper(data: bytes, tesseract_cmd: str | None) -> bytes:
    """The helper's reply for this photo.

    Raises:
        PhotoTimeoutError: It didn't finish in HELPER_SECONDS, and was stopped.
        PhotoError: It ended without a reply, such as when the server ran out of memory.
    """
    environment = {name: os.environ[name] for name in HELPER_ENVIRONMENT if name in os.environ}
    environment["OMP_THREAD_LIMIT"] = "1"  # Tesseract: leave a processor for the site
    helper = subprocess.Popen(
        [*HELPER_COMMAND, *([tesseract_cmd] if tesseract_cmd else [])],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=environment,
        start_new_session=True,
    )
    try:
        reply, complaint = helper.communicate(data, timeout=HELPER_SECONDS)
    except subprocess.TimeoutExpired as error:
        _stop(helper)
        raise PhotoTimeoutError from error
    if helper.returncode != 0 or not reply:
        last_line = complaint.decode("utf-8", errors="replace").strip().rpartition("\n")[2]
        logger.error("The photo helper ended with code %s: %s", helper.returncode, last_line)
        raise PhotoError("That photo couldn't be read. Try another one.")
    return reply


def read_photo(data: bytes, tesseract_cmd: str | None = None) -> PhotoPage:
    """Read the text in an uploaded photo, in a helper process.

    It takes up to HELPER_SECONDS: call it from a worker thread, and one photo at a time
    (photo_queue.py).

    Args:
        data: The uploaded file's bytes.
        tesseract_cmd: Where Tesseract is installed (`paths.tesseract`), or None to find it
            on the PATH.

    Raises:
        PhotoError: The photo is unusable, Tesseract isn't set up, or no text was found.
        PhotoTimeoutError: Reading took too long.
    """
    check_upload(len(data), data[:16])
    first_line, _, jpeg = _ask_helper(data, tesseract_cmd).partition(b"\n")
    reply = json.loads(first_line)
    if reply.get("timed_out"):
        raise PhotoTimeoutError
    if "problem" in reply:
        raise PhotoError(reply["problem"])
    if not _LETTER_RE.search(reply["text"]):
        raise PhotoError(
            "We couldn't find any writing in that photo. Try again closer, straight on and in "
            "good light."
        )
    return PhotoPage(reply["text"], jpeg, reply.get("title"))


def draft_from_text(
    text: str, section: str, contributor: str, title: str | None = None
) -> dict[str, Any]:
    """A draft recipe from the text read from a photo.

    The whole photo is one recipe. Its text is sorted into ingredients, steps and notes
    (page_sorting.py); what can't be sorted stays in the notes for the edit form. With no
    title on the page it is called "Recipe from a photo" until its owner names it.

    Args:
        text: The text the OCR returned, with a blank line between blocks.
        section: The section (meal type) to file the recipe under.
        contributor: The name credited, the person who uploaded it.
        title: The line in the largest letters, if there was one.

    Returns:
        A recipe dict that fits the schema, with a new id; its source is "photo upload".

    Raises:
        PhotoError: Nothing readable was left after cleaning the text.
    """
    if not clean_lines(text):
        raise PhotoError("We couldn't find any writing in that photo.")
    page = sort_page(text, title)
    lines = [
        page.title or UNTITLED,
        *(["Ingredients", *page.ingredients] if page.ingredients else []),
        *(["Instructions", *page.steps] if page.steps else []),
        *page.nutrition,
    ]
    recipe = parse_recipe_block(lines, section, Path("photo.jpg"), "photo upload", None)
    recipe["servings"] = page.servings or recipe["servings"]
    recipe["time"] = {"prep_minutes": page.prep_minutes, "cook_minutes": page.cook_minutes}
    if page.notes:
        recipe["notes"] = "\n\n".join(page.notes)
    recipe["content_hash"] = compute_content_hash(recipe)
    recipe["id"] = generate_id(recipe["title"])
    recipe["contributor"] = contributor
    problems = validate_recipe(recipe)
    if problems:  # a bug, not the person's fault; still never lose the upload
        raise PhotoError("That photo couldn't be turned into a recipe. You can type it in instead.")
    return recipe
