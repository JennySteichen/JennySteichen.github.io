"""
Turning photos of a recipe into a draft recipe.

A person photographs a cookbook page or a recipe card on their phone and uploads it, with a
second photo when the recipe goes on to another page. The photos are read with Tesseract (OCR),
the text is sorted into a title, ingredients, steps and notes (page_sorting.py), and the result
is a *draft*: private, owned by the person, and opened in the edit form next to the photo. OCR
of a phone photo is often rough, so the draft is a starting point and the edit form is the fix,
never a dead end.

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
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from astras_recipe_app.page_sorting import sort_page
from astras_recipe_app.photo_reader import NOT_A_PHOTO, PhotoError, PhotoTimeoutError, pack
from astras_recipe_app.recipe_draft import build_draft
from astras_recipe_app.recipe_ingest import clean_lines

__all__ = ["PhotoError", "PhotoText", "PhotoTimeoutError", "draft_from_text", "read_photos"]

logger = logging.getLogger(__name__)

MAX_PHOTO_BYTES = 15 * 1024 * 1024  # for all the photos of a recipe together
MEDIA_TYPES = {".jpg": "image/jpeg", ".png": "image/png"}  # older uploads may be PNG
UNTITLED = "Recipe from a photo"
NO_WRITING = (
    "We couldn't find any writing in that photo. Try again closer, straight on and in good light."
)
HELPER_SECONDS = 30.0  # for each photo: the helper gives up at 25; this stops one that hangs
HELPER_COMMAND = (sys.executable, "-I", "-m", "astras_recipe_app.photo_reader")
# All the helper may see of this process's environment: never the sign-in secrets.
HELPER_ENVIRONMENT = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "LANG", "TESSDATA_PREFIX")

_JPEG_START = b"\xff\xd8\xff"
_PNG_START = b"\x89PNG\r\n\x1a\n"
_LETTER_RE = re.compile(r"[^\W\d_]")


@dataclass(frozen=True)
class PhotoText:
    """The photos of a recipe, read: their text in order, with a blank line between blocks, the
    cleaned-up JPEG to keep, and the line in the largest letters if there was one."""

    text: str
    jpeg: bytes
    title: str | None = None


def _about_page(number: int, count: int, problem: str) -> PhotoError:
    """The problem with one photo, saying which when there are more."""
    return PhotoError(f"Page {number}: {problem}" if count > 1 else problem)


def check_upload(photos: Sequence[tuple[int, bytes]]) -> None:
    """Refuse photos that can't be usable, from their size and first bytes alone.

    Args:
        photos: The size and the first 16 bytes of each, in page order.

    Raises:
        PhotoError: There are none or one is empty, they are too large, or one isn't a JPEG
            or PNG.
    """
    if not photos or not photos[0][0]:
        raise PhotoError("Choose a photo first.")
    if sum(size for size, _ in photos) > MAX_PHOTO_BYTES:
        limit = f"(the limit is {MAX_PHOTO_BYTES // (1024 * 1024)} MB)"
        raise PhotoError(
            f"That photo is too large {limit}. Try a smaller one."
            if len(photos) == 1
            else f"Those photos are too large together {limit}. Try smaller ones."
        )
    for number, (_, start) in enumerate(photos, start=1):
        if not start.startswith((_JPEG_START, _PNG_START)):
            raise _about_page(number, len(photos), NOT_A_PHOTO)


def _stop(helper: subprocess.Popen[bytes]) -> None:
    """Stop the helper and the Tesseract it started."""
    if sys.platform == "win32":
        helper.kill()
    else:
        with contextlib.suppress(ProcessLookupError):  # it ended by itself just now
            os.killpg(helper.pid, signal.SIGKILL)  # it was started as its own group's leader
    helper.communicate()


def _ask_helper(photos: Sequence[bytes], tesseract_cmd: str | None) -> bytes:
    """The helper's reply for these photos.

    Raises:
        PhotoTimeoutError: It didn't finish in HELPER_SECONDS a photo, and was stopped.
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
        reply, complaint = helper.communicate(pack(photos), timeout=HELPER_SECONDS * len(photos))
    except subprocess.TimeoutExpired as error:
        _stop(helper)
        raise PhotoTimeoutError from error
    if helper.returncode != 0 or not reply:
        last_line = complaint.decode("utf-8", errors="replace").strip().rpartition("\n")[2]
        logger.error("The photo helper ended with code %s: %s", helper.returncode, last_line)
        raise PhotoError("That photo couldn't be read. Try another one.")
    return reply


def read_photos(photos: Sequence[bytes], tesseract_cmd: str | None = None) -> PhotoText:
    """Read the text in the uploaded photos of one recipe, in a helper process.

    It takes up to HELPER_SECONDS a photo: call it from a worker thread, and for one recipe at
    a time (photo_queue.py).

    Args:
        photos: The bytes of each uploaded file, in page order.
        tesseract_cmd: Where Tesseract is installed (`paths.tesseract`), or None to find it
            on the PATH.

    Raises:
        PhotoError: A photo is unusable or has no text, or Tesseract isn't set up.
        PhotoTimeoutError: Reading took too long.
    """
    check_upload([(len(data), data[:16]) for data in photos])
    first_line, _, jpeg = _ask_helper(photos, tesseract_cmd).partition(b"\n")
    reply = json.loads(first_line)
    if reply.get("timed_out"):
        raise PhotoTimeoutError
    if "problem" in reply:
        raise _about_page(reply["page"], len(photos), reply["problem"])
    pages = reply["pages"]
    for number, page in enumerate(pages, start=1):
        if not _LETTER_RE.search(page["text"]):
            raise _about_page(number, len(photos), NO_WRITING)
    title = next((page["title"] for page in pages if page["title"]), None)
    return PhotoText("\n\n".join(page["text"] for page in pages), jpeg, title)


def draft_from_text(
    text: str, section: str, contributor: str, title: str | None = None
) -> dict[str, Any]:
    """A draft recipe from the text read from a photo.

    All of it is one recipe. Its text is sorted into ingredients, steps and notes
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
    try:
        return build_draft(page, UNTITLED, section, contributor, "photo upload", "jpg")
    except ValueError as error:  # a bug, not the person's fault
        logger.exception("A photo could not be made into a draft")
        raise PhotoError(
            "That photo couldn't be turned into a recipe. You can type it in instead."
        ) from error
