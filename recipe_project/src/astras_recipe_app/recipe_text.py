"""
Turning pasted text or a plain text file into a draft recipe.

The text may come from an email, a message, a website or a .txt file. It is sorted like the
text of a photo (page_sorting.py), except that its amounts are taken as written. Nothing is
thrown away: what can't be sorted goes into the notes of the draft.
"""

import codecs
import logging
import re
from pathlib import Path
from typing import Any

from astras_recipe_app.page_sorting import sort_page
from astras_recipe_app.recipe_draft import build_draft
from astras_recipe_app.recipe_ingest import title_from_file_name

logger = logging.getLogger(__name__)

MAX_CHARACTERS = 50_000  # about 20 printed pages
MAX_FILE_BYTES = 200 * 1024  # under the 256 KB that Nginx lets through
UNTITLED = "Recipe from text"
NOT_TEXT = (
    "That isn't a plain text file. Open it, copy the recipe, and paste it into the box instead."
)

_LETTER_RE = re.compile(r"[^\W\d_]")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0e-\x1f]")  # never in text; files of other kinds have many
_OTHER_KINDS = (b"%PDF", b"PK\x03\x04", b"{\\rtf")


class TextError(Exception):
    """The text can't be used; the message says why in words for the person who sent it."""


def decode_file(data: bytes) -> str:
    """The text of an uploaded text file, from Windows, a Mac or a phone.

    Raises:
        TextError: It is too large or isn't plain text.
    """
    if len(data) > MAX_FILE_BYTES:
        raise TextError(f"That file is too large (the limit is {MAX_FILE_BYTES // 1024} KB).")
    if data.startswith(_OTHER_KINDS):
        raise TextError(NOT_TEXT)
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):  # "Unicode" in old Notepad
        text = data.decode("utf-16", errors="replace")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
    if _CONTROL_RE.search(text):
        raise TextError(NOT_TEXT)
    return text


def draft_from_text(
    text: str, section: str, contributor: str, file_name: str | None = None
) -> dict[str, Any]:
    """A draft recipe from text a person pasted, or from their text file.

    Args:
        text: The text, with one recipe.
        section: The section (meal type) to file the recipe under.
        contributor: The name credited, the person who added it.
        file_name: The file's name, which names a recipe that has no title.

    Raises:
        TextError: There is nothing to read, or too much.
    """
    if not _LETTER_RE.search(text):
        raise TextError("There's no text in that file." if file_name else "Paste a recipe first.")
    if len(text) > MAX_CHARACTERS:
        raise TextError("That's too long for one recipe. Add one recipe at a time.")
    untitled = title_from_file_name(Path(file_name)) if file_name else ""
    if not _LETTER_RE.search(untitled):
        untitled = UNTITLED
    source = "text file" if file_name else "pasted text"
    try:
        return build_draft(
            sort_page(text, typed=True), untitled, section, contributor, source, "txt"
        )
    except ValueError as error:  # a bug, not the person's fault
        logger.exception("Text could not be made into a draft")
        raise TextError(
            "That text couldn't be turned into a recipe. You can type it in instead."
        ) from error
