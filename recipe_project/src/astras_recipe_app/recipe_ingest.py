import argparse
import hashlib
import json
import logging
import re
import uuid
import zipfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import pdfplumber
import pytesseract
from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from docx.oxml.ns import qn
from docx.table import Table
from odf import teletype
from odf.namespaces import TEXTNS
from odf.opendocument import load as load_odt
from PIL import Image
from slugify import slugify

from astras_recipe_app.calculate_nutrition import (
    NutritionIndex,
    calculate_recipe_nutrition,
    load_configured_index,
)
from astras_recipe_app.config_utils import (
    DEFAULT_CONFIG_PATH,
    load_config,
    require_contributor,
    require_dir,
    require_path,
)
from astras_recipe_app.dietary_rules import infer_dietary_tags
from astras_recipe_app.formatting_utils import normalize_meal_type
from astras_recipe_app.ingredient_parsing import (
    is_ingredient_debris,
    is_ingredient_heading,
    parse_ingredient_heading,
    parse_ingredient_line,
    split_ingredient_line,
)
from astras_recipe_app.logging_utils import configure_logging_from_config
from astras_recipe_app.read_file_utils import convert_doc_to_text, read_text_file_safely
from astras_recipe_app.schema_validator import validate_recipe
from astras_recipe_app.stated_nutrition import (
    is_continuation_line,
    is_nutrition_heading,
    is_nutrition_line,
    parse_stated_nutrition,
)

logger = logging.getLogger(__name__)

# Used when config.yaml has no processing.supported_extensions key.
DEFAULT_SUPPORTED_EXTENSIONS = {".docx", ".doc", ".txt", ".odt", ".pdf", ".png", ".jpg", ".jpeg"}

# Loaded config. The CLI below sets it; other entry points that call read_file()
# (e.g. recipe_dedup.py) must set it too, since .doc and image readers need
# paths.libreoffice / paths.tesseract from it.
# One parsed recipe, and the records of recipes already written (see load_existing_index).
Recipe = dict[str, Any]
ExistingRecord = dict[str, Any]
SourceIndex = dict[tuple[str, str], ExistingRecord]
HashIndex = dict[str, ExistingRecord]

config: dict = {}


# -------------------------
# Utility helpers
# -------------------------


def generate_id(title: str) -> str:
    """A new recipe id: the title as a slug plus a random suffix."""
    return f"{slugify(title, max_length=60)}-{uuid.uuid4().hex[:8]}"


def stable_id(title: str, source_file: str, root: Path | None = None) -> str:
    """
    A recipe id that is the same on every run: the title as a slug plus a suffix
    taken from where the recipe came from (its source file, relative to `root`
    when given so the folder can move, and its title as read from that file).
    Editing the recipe keeps its id; renaming or moving its file does not.
    """
    path = Path(source_file)
    if root is not None and path.is_relative_to(root):
        path = path.relative_to(root)
    key = f"{path.as_posix().casefold()}|{title}"
    suffix = hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]
    return f"{slugify(title, max_length=60)}-{suffix}"


def compute_content_hash(recipe: Recipe) -> str:
    """
    Stable fingerprint of a recipe's *parsed* content, used to tell whether
    two recipes are the same, one is an edited version of the other, or
    they're genuinely different (e.g. a dairy-free fork).

    Deliberately built from parsed/normalized fields, not raw_text or file
    bytes -- so re-OCR'ing the same document, or other purely cosmetic
    differences, don't look like a content change.
    """
    canonical = {
        "title": recipe["title"],
        "servings": recipe["servings"],
        "time": recipe["time"],
        "ingredients": [
            {
                "normalized_name": ing["normalized_name"],
                "quantity": ing["quantity"],
                "unit": ing["unit"],
                "notes": ing["notes"],
            }
            for ing in recipe["ingredients"]
        ],
        "instructions": recipe["instructions"],
    }
    blob = json.dumps(canonical, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def load_existing_index(json_recipe_dir: str | Path) -> tuple[SourceIndex, HashIndex]:
    """
    Scan already-ingested recipe JSONs and index them two ways:
    - by_source: (resolved source file path, title) -> record
      Catches "I edited the original recipe" -- same file, same title,
      content may have changed.
    - by_hash: content_hash -> record
      Catches "this is the same recipe" regardless of file path -- an
      exact duplicate, or a file that moved to a new folder.

    Recipes ingested before content_hash existed are hashed on the fly so
    they still participate in dedup without needing to be re-ingested first.
    """
    by_source = {}
    by_hash = {}

    for json_path in Path(json_recipe_dir).rglob("*.json"):
        try:
            with open(json_path, encoding="utf-8") as f:
                existing = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            logger.warning("Skipping unreadable existing JSON %s: %s", json_path, e)
            continue

        try:
            content_hash = existing.get("content_hash") or compute_content_hash(existing)
        except (KeyError, TypeError) as e:
            logger.warning("Skipping malformed existing JSON %s: %s", json_path, e)
            continue

        source_path = existing.get("source", {}).get("file_path")
        title = existing.get("title")

        record = {
            "id": existing.get("id"),
            "path": json_path,
            "content_hash": content_hash,
            "meal_type": existing.get("meal_type"),
        }

        if source_path and title:
            by_source[(source_path, title)] = record
        # First-seen wins if multiple existing files somehow share a hash;
        # any of them is a valid target to update in place.
        by_hash.setdefault(content_hash, record)

    return by_source, by_hash


def starts_with_quantity(line: str) -> bool:
    """True for a line that opens with an amount ("1 cup", "½ tsp"): an ingredient, not a title."""
    return bool(_QUANTITY_START_RE.match(line))


def _wraps_ingredient(ingredients: list[dict[str, Any]], line: str) -> bool:
    """True when `line` is the rest of the ingredient before it, which was hard-wrapped: that
    one ends with a comma and this one opens with no amount."""
    if not ingredients or ingredients[-1].get("kind") == "heading":
        return False
    return ingredients[-1]["raw_text"].rstrip().endswith(",") and not starts_with_quantity(line)


def clean_lines(text: str) -> list[str]:
    """The non-blank lines of a text, stripped, without any byte-order mark."""
    # "﻿" is a byte-order mark some editors put at the start of a file;
    # it's invisible but isn't whitespace, so strip() alone keeps it.
    text = text.replace("﻿", "")
    return [line.strip() for line in text.splitlines() if line.strip()]


# "Title: Almond Milk" / "RECIPE: Mush" -- an explicit title label, used by
# recipe-program exports and the recipe .txt templates.
_TITLE_LABEL_RE = re.compile(r"^(?:title|recipe)\s*:\s*(?=\S)", re.IGNORECASE)


# "Page 6", "Page 3 of 47" -- page numbers from PDFs, never titles.
_PAGE_LINE_RE = re.compile(r"^page\s+\d+\b", re.IGNORECASE)
# A PDF page header or footer: "The Art of Flavor July 10, 2007 Page 38 of 47".
_PAGE_OF_RE = re.compile(r"\bpage\s+\d+\s+of\s+\d+\b", re.IGNORECASE)
# Two sentences run together: "... in San Francisco and Sacramento. She".
# Not "2. Kadhi", "B. Carrot Sabzi" or "(Approx. 2000 kcal/day)".
_SENTENCE_BREAK_RE = re.compile(r"[a-z]{3,}\.\s+[A-Z]")


# "---", "***", "====" -- section separators in the Recipe Book exports.
# Any line with no letters or digits carries no recipe content.
_SEPARATOR_RE = re.compile(r"^[\W_]+$")


# "Category: Entree" -- the recipe program's own category for the recipe.
_CATEGORY_RE = re.compile(r"^category\s*:\s*(\S.*)$", re.IGNORECASE)


# "SOURCE: Pat Example", "Author: ...", "Last Updated: 9/4/2009" -- labeled
# details about a recipe, not part of its ingredients.
_METADATA_LABEL_RE = re.compile(
    r"^(?:source|author|category|cuisine|tags|keys|last updated|adapted from|from)\s*:",
    re.IGNORECASE,
)


# "2 cups rice", "¾ cup brown sugar", "1/2 tsp salt" -- starts with an amount.
_QUANTITY_START_RE = re.compile(r"^(?:\d|[¼½¾⅓⅔⅛⅜⅝⅞])")

_STEP_VERBS = {
    "add",
    "bake",
    "blend",
    "boil",
    "bring",
    "chop",
    "combine",
    "cook",
    "cool",
    "cover",
    "fry",
    "garnish",
    "heat",
    "let",
    "mix",
    "oven",
    "peel",
    "place",
    "pour",
    "preheat",
    "put",
    "roast",
    "serve",
    "simmer",
    "soak",
    "spread",
    "stir",
    "toss",
    "transfer",
    "whisk",
}


def starts_with_cooking_verb(line: str) -> bool:
    """True for a line whose first word is one that steps start with ("Bake", "Stir")."""
    return re.split(r"\W+", line.lower(), maxsplit=1)[0] in _STEP_VERBS


def _looks_like_step(line: str) -> bool:
    """
    For a recipe with no headings or numbered steps: does this line read like
    the start of the method rather than an ingredient? An amount at the start
    always means an ingredient ("¼ teaspoon salt (I like things salty, so...)").
    """
    if _QUANTITY_START_RE.match(line):
        return False
    return (
        starts_with_cooking_verb(line)
        or line.rstrip().endswith((".", "!"))
        or len(line.split()) >= 8
    )


def _is_step_sentence(line: str) -> bool:
    """
    'Pour the wet mixture into the dry ingredients.' -- a full sentence that
    starts with a cooking verb: the method has begun, even with no heading.
    """
    words = line.split()
    return (
        not _QUANTITY_START_RE.match(line)
        and starts_with_cooking_verb(line)
        and len(words) >= 5
        and line.rstrip().endswith((".", "!"))
    )


def _amount_follows(lines: list[str]) -> bool:
    """True if a line starting with an amount comes before the next section
    heading: the ingredient list isn't over yet ("Soak the beans overnight."
    as a note in the middle of a list)."""
    for line in lines:
        if detect_section_headers(line):
            return False
        if _QUANTITY_START_RE.match(line):
            return True
    return False


def _continues_previous_line(previous: str, line: str) -> bool:
    """
    True when a step was hard-wrapped onto the next line ("Soak in a large
    bowl" / "for at least 5 hours."): the earlier line has no closing
    punctuation and this one starts in lowercase.
    """
    return not re.search(r"[.!?:;)]\s*$", previous) and line[:1].islower()


def is_labeled_title(line: str) -> bool:
    """True for a line that labels its title, such as `Title: Almond Milk` or `RECIPE: Mush`."""
    return bool(_TITLE_LABEL_RE.match(line))


# "Sprouted Mung Lentils2006-03-28T00:00:00Source: Pat Example" -- an .odt
# date field (and whatever follows it) glued onto the recipe name.
_GLUED_TIMESTAMP_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}.*$")


_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)

# Words kept lowercase when an ALL-CAPS title is recapitalized.
_SMALL_WORDS = {"a", "an", "and", "as", "at", "for", "in", "of", "on", "or", "the", "to", "with"}


def _title_from_url(url: str) -> str:
    """'http://site.com/8945/natural-ginger-ale/' -> 'Natural Ginger Ale'."""
    segments = [s for s in re.split(r"[/?#]", url.split("://", 1)[-1])[1:] if s]
    words = [s for s in segments if re.search(r"[A-Za-z]", s)]
    if not words:
        return ""
    return " ".join(w.capitalize() for w in re.split(r"[-_+]+", words[-1]) if w)


def _recapitalize(title: str) -> str:
    """'KETO CHOCOLATE ECLAIRS WITH LOW CARB' -> 'Keto Chocolate Eclairs with Low Carb'."""
    words = title.lower().split()
    return " ".join(
        w if i > 0 and w in _SMALL_WORDS else w[:1].upper() + w[1:] for i, w in enumerate(words)
    )


def clean_title(line: str) -> str:
    """
    The recipe name as it should be shown:
    - no 'Title:'/'RECIPE:' label or glued-on date field
    - no web address; a title that is only an address becomes the page name
      in it, and a "- Site Name" before the address goes with it
    - no trailing word "Recipe" ("Flatbread Crust Recipe" -> "Flatbread Crust")
    - ALL CAPS recapitalized ("PALAK TOFU" -> "Palak Tofu")
    """
    title = _GLUED_TIMESTAMP_RE.sub("", _TITLE_LABEL_RE.sub("", line)).strip()
    urls = _URL_RE.findall(title)
    if urls:
        without = _URL_RE.sub("", title).strip()
        title = re.sub(r"\s+[-–—|]\s+[^-–—|]+$", "", without).strip() or _title_from_url(urls[0])
    title = re.sub(r"\s+recipe$", "", title, flags=re.IGNORECASE)
    letters = [c for c in title if c.isalpha()]
    if len(letters) > 1 and all(c.isupper() for c in letters):
        title = _recapitalize(title)
    elif title[:1].islower():
        title = title[0].upper() + title[1:]  # "okra" -> "Okra"
    return title


# "DOSA FILLING INGREDIENTS:", "Filling ingredients:" -- a named ingredient
# list. Needs the colon or capitals, so "Mix the dry ingredients" stays a step.
_NAMED_INGREDIENTS_RE = re.compile(r"^[\w ,&/'()-]{0,40}\bingredients\s*:$", re.IGNORECASE)
_NAMED_INGREDIENTS_CAPS_RE = re.compile(r"^[A-Z ,&/'()-]{0,40}\bINGREDIENTS$")

# "EARLY PREPARATION:", "Main Preparation:", "EARLY PREPARATION 1 (16--24 hours
# in advance):" -- the method headings of the Art of Flavor recipes. They start
# the instructions and are kept in them as subheadings.
_PREPARATION_HEADING_RE = re.compile(
    r"^(?:(?:early|main|final|advance|day[- ]before)\s+)?preparation\b(?!\s+time)[^:]{0,40}:$",
    re.IGNORECASE,
)

# "1) Rinse the rice.", "2. Soak overnight." -- a numbered step. A word must
# follow the number, so "1) 2 cups rice" isn't one.
_NUMBERED_STEP_RE = re.compile(r"^\(?\d{1,2}[.)]\s+[A-Za-z]")


def is_preparation_heading(line: str) -> bool:
    """True for a line that is a preparation heading, such as `Preparation` or `Steps`."""
    return bool(_PREPARATION_HEADING_RE.match(line))


# "Preparation", "Steps", "How to make it:" -- a whole line naming the method.
# Not "Preparation time: 10 minutes". (Longer headings ending in "method" were
# tried and dropped: a PDF that lost its columns reads "EQUIPMENT INSTRUCTIONS".)
_METHOD_HEADING_RE = re.compile(
    r"^(?:preparation|procedure|steps|how\s+to\s+make(?:\s+it)?)\s*:?$",
    re.IGNORECASE,
)


def detect_section_headers(line: str) -> str | None:
    """
    "ingredients", "instructions", "nutrition" (a nutrition estimate: not
    recipe content) or None. A leading symbol is ignored: emoji headings like
    "🥣 Ingredients:" come out of some files as "? Ingredients:".
    """
    line = re.sub(r"^[\W_]+", "", line)
    headers = {
        "ingredients": ["ingredients"],
        "instructions": ["instructions", "directions", "method"],
    }
    lower = line.lower()
    for section, keywords in headers.items():
        if any(lower.startswith(k) for k in keywords):
            return section
    if _METHOD_HEADING_RE.match(line):
        return "instructions"
    if is_nutrition_heading(line):
        return "nutrition"
    if _NAMED_INGREDIENTS_RE.match(line) or _NAMED_INGREDIENTS_CAPS_RE.match(line):
        return "ingredients"
    if is_preparation_heading(line):
        return "instructions"
    return None


# "Serves 4", "Servings: 6", "Serves 4-6", "Serves 4 to 6" -- any number counts.
_SERVES_RE = re.compile(
    r"^(?:serves|servings)\b\s*:?\s*(?:about\s+)?(\d+)(?:\s*(?:-|–|to)\s*\d+)?\b",
    re.IGNORECASE,
)
# "Makes 8 servings", "Yield: 4 servings", "4 servings" -- only when the unit
# is explicitly servings/portions/people. "Makes 12 cookies" is ambiguous
# (12 cookies isn't necessarily 12 servings), so it deliberately doesn't match.
_YIELD_RE = re.compile(
    r"^(?:(?:makes|yields?)\b\s*:?\s*(?:about\s+)?)?(\d+)(?:\s*(?:-|–|to)\s*\d+)?"
    r"\s+(?:servings?|portions?|people)\b",
    re.IGNORECASE,
)


def parse_servings(line: str) -> int | None:
    """
    Return the number of servings a line declares, or None if it isn't a
    servings line. For a range ("Serves 4-6") the lower number is used --
    the conservative choice for per-serving nutrition.
    """
    stripped = line.strip()
    match = _SERVES_RE.match(stripped) or _YIELD_RE.match(stripped)
    if not match:
        return None
    servings = int(match.group(1))
    return servings if servings > 0 else None


# -------------------------
# File readers
# -------------------------


def _docx_paragraph_text(p: Any) -> str:
    """A paragraph's text, including runs inside content controls and links."""
    parts = []
    for node in p.iter(qn("w:t"), qn("w:tab"), qn("w:br")):
        if node.tag == qn("w:t"):
            parts.append(node.text or "")
        else:
            parts.append("\t" if node.tag == qn("w:tab") else "\n")
    return "".join(parts)


def read_docx(path: str | Path) -> str:
    """
    Text of every paragraph, table cell and content control, in document
    order. Some recipe templates keep the ingredients and steps in a table
    or in fill-in content controls, so reading top-level paragraphs alone
    loses the whole recipe.
    """
    doc = Document(str(path))
    lines = []

    def walk(container: Any) -> None:
        for child in container.iterchildren():
            if child.tag == qn("w:p"):
                lines.append(_docx_paragraph_text(child))
            elif child.tag == qn("w:tbl"):
                for row in Table(child, doc).rows:
                    seen_cells = []  # holding them keeps lxml's element objects stable
                    for cell in row.cells:
                        if any(cell._tc is seen for seen in seen_cells):
                            continue  # a merged cell repeats across columns
                        seen_cells.append(cell._tc)
                        walk(cell._tc)
            elif child.tag == qn("w:sdt"):
                for content in child.iterchildren(qn("w:sdtContent")):
                    walk(content)

    walk(doc.element.body)
    return "\n".join(lines)


_ODT_TEXT_BLOCKS = {(TEXTNS, "p"), (TEXTNS, "h")}


def read_odt(path: str | Path) -> str:
    """
    Text of every paragraph *and heading*, in document order. Recipe titles
    are usually headings, so reading paragraphs alone loses the title.
    """
    doc = load_odt(path)
    lines = []

    def walk(node: Any) -> None:
        for child in node.childNodes:
            if getattr(child, "qname", None) in _ODT_TEXT_BLOCKS:
                lines.append(teletype.extractText(child))
            else:
                walk(child)

    walk(doc.text)
    return "\n".join(lines)


def read_pdf(path: str | Path) -> str:
    """The text of every page of a PDF."""
    with pdfplumber.open(path) as pdf:
        pages = [page.extract_text() or "" for page in pdf.pages]
    return "\n".join(pages)


def read_image(path: str | Path) -> str:
    """
    OCR a photographed/scanned recipe-text image (e.g. a photo of a recipe
    card) into plain text, same role as the other readers below -- the
    image IS the recipe's text source, not a dish photo (that's separate,
    not-yet-built territory).
    """
    tesseract_cmd = config.get("paths", {}).get("tesseract")
    if tesseract_cmd:
        pytesseract.pytesseract.tesseract_cmd = tesseract_cmd

    with Image.open(path) as img:
        return pytesseract.image_to_string(img)


def _libreoffice_path() -> Path:
    """Where LibreOffice is (config paths.libreoffice, from LIBREOFFICE_PATH)."""
    soffice = config.get("paths", {}).get("libreoffice")
    if not soffice:
        raise RuntimeError("LibreOffice isn't configured: set LIBREOFFICE_PATH in .env")
    return Path(soffice)


def read_file(path: Path) -> str:
    """The text of a recipe file, read the way its type needs.

    Args:
        path: A supported recipe file.

    Returns:
        The text of the file.
    """
    ext = path.suffix.lower()

    # --- Legacy Word: always convert to text ---
    if ext == ".doc":
        soffice_path = _libreoffice_path()
        return convert_doc_to_text(path, soffice_path)

    # --- Modern Word: try normal parsing first ---
    if ext == ".docx":
        try:
            return read_docx(path)
        except (PackageNotFoundError, zipfile.BadZipFile, KeyError, SyntaxError) as e:
            # Not a Word file (python-docx's PackageNotFoundError, or a bad zip), a zip without
            # the Word parts, or broken XML (lxml's XMLSyntaxError is a SyntaxError): the errors
            # a damaged or mislabeled .docx raised when tried. LibreOffice can sometimes still
            # read it.
            logger.warning(
                "Failed to parse DOCX normally; falling back to text conversion: %s (%s)",
                path,
                e,
            )
            soffice_path = _libreoffice_path()
            return convert_doc_to_text(path, soffice_path)

    # --- OpenDocument ---
    if ext == ".odt":
        return read_odt(path)

    # --- Plain text ---
    if ext == ".txt":
        return read_text_file_safely(path)

    # --- PDF ---
    if ext == ".pdf":
        return read_pdf(path)

    # --- Photographed/scanned recipe text ---
    if ext in (".png", ".jpg", ".jpeg"):
        return read_image(path)

    raise ValueError(f"Unsupported file type: {path}")


# -------------------------
# Recipe extraction
# -------------------------


# One-word headings for a part of a recipe ("Filling" in a samosa recipe,
# "Finish" in a kadhi recipe) -- never the start of a new recipe.
_SUBSECTION_WORDS = {
    "assembly",
    "batter",
    "combine",
    "crust",
    "dough",
    "dressing",
    "filling",
    "finish",
    "frosting",
    "garnish",
    "glaze",
    "sauce",
    "spices",
    "to serve",
    "topping",
    "toppings",
}
_LOWERCASE_TITLE_PARTICLES = {
    "a",
    "an",
    "and",
    "as",
    "at",
    "but",
    "by",
    "for",
    "from",
    "in",
    "into",
    "nor",
    "of",
    "on",
    "or",
    "over",
    "the",
    "to",
    "with",
}


def split_into_recipes(lines: list[str]) -> list[list[str]]:
    """
    Heuristic:
    - New recipe starts at a title-like line
    - Title = short line with title capitalization (allowing common lowercase
      particles), not a section header, servings line, or metadata label
      ("Instructions" is never a title)
    - A split only happens once the current block has reached its
      instructions section, so a Title-Case line inside an ingredient list
      can't cut a recipe in half.
    - An explicitly labeled title ("Title: X", "RECIPE: X") always starts a
      new recipe, whatever its capitalization. Lines before it that have no
      recipe sections yet (e.g. "SOURCE: ...") belong to that recipe.
    """
    recipes = []
    current = []

    def is_title_case(line: str) -> bool:
        if line == line.title():
            return True
        words = line.split()
        return bool(words) and all(
            word == word.title()
            or (
                index > 0 and word.casefold() in _LOWERCASE_TITLE_PARTICLES and word == word.lower()
            )
            for index, word in enumerate(words)
        )

    def looks_like_title(line: str) -> bool:
        return (
            len(line) < 80
            and any(c.isalpha() for c in line)  # not a "---" separator
            and is_title_case(line)
            and line.casefold() not in _SUBSECTION_WORDS
            and not line.endswith((".", ":"))  # "Main Preparation:" is a label
            and not _PAGE_LINE_RE.match(line)
            and not _PAGE_OF_RE.search(line)
            and not _SENTENCE_BREAK_RE.search(line)
            and not line.lower().startswith(
                (
                    "author:",
                    "source:",
                    "category:",
                    "cuisine:",
                    "serving",
                    "notes",
                    "note:",
                    "yield",
                    "makes",
                )
            )
            and detect_section_headers(line) is None
            and parse_servings(line) is None
        )

    def has_instructions_section(block: list[str]) -> bool:
        # True once the block has an instructions header followed by at
        # least one actual instruction line (a "---" separator isn't one).
        seen_header = False
        for line in block:
            if detect_section_headers(line) == "instructions":
                seen_header = True
            elif seen_header and any(c.isalpha() for c in line):
                return True
        return False

    def has_any_section(block: list[str]) -> bool:
        return any(detect_section_headers(line) for line in block)

    for line in lines:
        if is_labeled_title(line):
            if current and has_any_section(current):
                recipes.append(current)
                current = [line]
            else:
                # Preamble only (source/author lines): keep it with this recipe.
                current = [line, *current]
        elif looks_like_title(line):
            # Only split if current block has already reached its instructions
            if current and has_instructions_section(current):
                recipes.append(current)
                current = [line]
            else:
                current.append(line)
        else:
            current.append(line)

    if current:
        recipes.append(current)

    return recipes


def parse_recipe_block(
    block: list[str],
    meal_type: str,
    source_path: Path,
    resolved_source_path: str,
    nutrition_index: NutritionIndex | None = None,
) -> Recipe:
    """Parse one recipe's lines into a recipe dict.

    The id is left as None; the caller decides the recipe's identity.

    Args:
        block: The recipe's lines, title first.
        meal_type: The section of the file's folder.
        source_path: The source file.
        resolved_source_path: The source file's absolute path, as stored.
        nutrition_index: When given, nutrition is calculated.

    Returns:
        The recipe dict.
    """
    title = clean_title(block[0]) or block[0]

    ingredients = []
    instructions = []

    # A recipe with no section headings at all ("2 cups rice" ... "1) Rinse
    # the rice") is read as: ingredients until the first numbered step, or,
    # with no numbered steps, until the first line that reads like a step.
    has_headings = any(detect_section_headers(line) for line in block[1:])
    has_numbered_steps = any(_NUMBERED_STEP_RE.match(line) for line in block[1:])
    current_section = None if has_headings else "ingredients"
    servings = None
    category = None
    # Nutrition the recipe states itself: one list of lines per "Nutrition"
    # section or stand-alone nutrition line (with any wrapped continuation).
    nutrition_sets: list[list[str]] = []
    after_nutrition_line = False

    body = block[1:]
    for position, line in enumerate(body):
        if _SEPARATOR_RE.match(line):
            continue

        if current_section != "nutrition":
            if is_nutrition_line(line) and detect_section_headers(line) != "nutrition":
                nutrition_sets.append([line])
                after_nutrition_line = True
                continue
            if after_nutrition_line and is_continuation_line(line):
                nutrition_sets[-1].append(line)  # "658mg Sodium" wrapped onto its own line
                continue
        after_nutrition_line = False

        category_match = _CATEGORY_RE.match(line)
        if category_match and category is None and current_section != "instructions":
            category = category_match.group(1).strip()
            continue

        line_servings = parse_servings(line)
        if line_servings is not None:
            if servings is None:
                servings = line_servings
            continue

        section = detect_section_headers(line)
        if section:
            current_section = section
            if is_preparation_heading(line):
                instructions.append(line)  # "Early Preparation:" is a useful subheading
            if section == "nutrition":
                nutrition_sets.append([line])  # the heading may say "per muffin"
            continue

        starts_method = (
            (current_section != "instructions" and _NUMBERED_STEP_RE.match(line))
            or (
                current_section == "ingredients"
                and not has_headings
                and not has_numbered_steps
                and _looks_like_step(line)
            )
            or (
                current_section == "ingredients"
                and has_headings
                and _is_step_sentence(line)
                and not _amount_follows(body[position + 1 :])
            )
        )
        if starts_method:
            current_section = "instructions"

        if current_section == "nutrition":
            nutrition_sets[-1].append(line)
        elif current_section == "ingredients":
            if not has_headings and (_METADATA_LABEL_RE.match(line) or _URL_RE.match(line)):
                continue  # "SOURCE: Pat Example" or a web address above the list
            if is_ingredient_debris(line):
                logger.debug("Not an ingredient, dropped: %s", line)
            elif is_ingredient_heading(line):
                ingredients.append(parse_ingredient_heading(line))  # "Spices", "Optional:"
            elif _wraps_ingredient(ingredients, line):
                # "1 small onion (white or red)," then "peeled and cut into chunks".
                joined = f"{ingredients[-1]['raw_text']} {line}"
                ingredients[-1] = parse_ingredient_line(joined)
            else:
                # Two ingredients run together on one line become two.
                ingredients.extend(
                    parse_ingredient_line(part) for part in split_ingredient_line(line)
                )

        elif current_section == "instructions":
            if instructions and _continues_previous_line(instructions[-1], line):
                instructions[-1] = f"{instructions[-1]} {line}"
            else:
                instructions.append(line)

    if not has_headings and not instructions:
        ingredients = []  # no numbered steps either: no structure to go on

    recipe_text = "\n".join([*(i["raw_text"] for i in ingredients), *instructions])
    stated_nutrition = parse_stated_nutrition(nutrition_sets, servings, recipe_text)
    if stated_nutrition is not None and servings is None:
        servings = stated_nutrition["servings"]  # "YIELD: 24" in the nutrition block

    recipe = {
        # Placeholder; overwritten once we know whether this is a new
        # recipe or an update/move of an existing one (see process_recipe_dir).
        "id": None,
        "title": title,
        "author": None,
        "contributor": None,  # set from the config's `contributor` (see process_recipe_dir)
        "meal_type": meal_type,
        "category": category,
        "source": {"file_path": resolved_source_path, "file_type": source_path.suffix[1:]},
        "servings": servings,
        "time": {"prep_minutes": None, "cook_minutes": None},
        "ingredients": ingredients,
        "instructions": instructions,
        "tags": [],
        "nutrition": None,
    }
    recipe["tags"] = infer_dietary_tags(recipe)
    if stated_nutrition is not None:
        recipe["nutrition"] = stated_nutrition  # trusted as given; not recalculated
    elif nutrition_index is not None:
        recipe["nutrition"] = calculate_recipe_nutrition(recipe, nutrition_index)
    recipe["content_hash"] = compute_content_hash(recipe)

    return recipe


# -------------------------
# Main processing pipeline
# -------------------------


def resolve_recipe_identity(
    recipe: Recipe,
    resolved_source_path: str,
    meal_type: str,
    json_recipe_dir: Path,
    by_source: SourceIndex,
    by_hash: HashIndex,
) -> tuple[str, str, Path]:
    """
    Decide whether this parsed recipe is new, an update to an existing
    recipe (same source file + title, content changed), or a move/duplicate
    of an existing recipe found under a different source path (same
    content_hash). Returns (action, id, out_path) where action is one of
    "new", "updated", "moved", or "unchanged" ("unchanged" means: don't
    write anything, out_path/id point at the untouched existing file).
    """
    existing = by_source.get((resolved_source_path, recipe["title"]))
    if existing:
        if existing["content_hash"] == recipe["content_hash"]:
            return "unchanged", existing["id"], existing["path"]
        # Same file, same title, different content: an in-place edit of the
        # original. Keep a single JSON -- overwrite, don't accumulate.
        return "updated", existing["id"], existing["path"]

    moved = by_hash.get(recipe["content_hash"])
    if moved:
        # Same content found under a different source path: either the file
        # was moved/reorganized, or it's an exact duplicate of another file.
        # Either way, the plan is "only one JSON" -- reuse its id.
        out_path = moved["path"]
        if moved["meal_type"] != meal_type:
            # Moved to a different meal category folder; relocate the JSON
            # to match instead of leaving a stale copy behind.
            meal_dir = json_recipe_dir / meal_type
            meal_dir.mkdir(parents=True, exist_ok=True)
            new_path = meal_dir / moved["path"].name
            try:
                moved["path"].unlink()
            except OSError as e:
                logger.warning("Failed to remove stale JSON %s: %s", moved["path"], e)
            out_path = new_path
        return "moved", moved["id"], out_path

    meal_dir = json_recipe_dir / meal_type
    meal_dir.mkdir(parents=True, exist_ok=True)
    new_id = generate_id(recipe["title"])
    return "new", new_id, meal_dir / f"{new_id}.json"


# Folders that belong to an application, not to the recipe collection: a
# Scrivener project, a LaTeX build, a saved web page and its "_files" folder.
_BUNDLE_FOLDER_SUFFIXES = (".scriv", ".tex", ".html", ".htm")


def is_bundle_folder(name: str) -> bool:
    """True for a folder an application keeps a document's parts in (`_files`, `.scriv`)."""
    lower = name.lower()
    return lower.endswith(_BUNDLE_FOLDER_SUFFIXES) or lower.endswith("_files")


def is_source_candidate(
    file_path: Path, supported_extensions: Iterable[str], root: Path | None = None
) -> bool:
    """
    True for a file ingest should read: a supported type, not an editor lock
    file, and (given the recipe folder as root) not inside an application's
    folder -- their files are its internals (synopses, version numbers,
    images), not recipes.
    """
    # "~$" files are Word/LibreOffice lock files left behind by an open
    # document, not real recipe content.
    if file_path.suffix.lower() not in supported_extensions or file_path.name.startswith("~$"):
        return False
    if root is not None:
        folders = file_path.relative_to(root).parts[:-1]
        if any(is_bundle_folder(folder) for folder in folders):
            return False
    return True


def title_from_file_name(file_path: Path) -> str:
    """'ApplePie.txt' -> 'Apple Pie', 'Oatmeal_Breakfast.odt' -> 'Oatmeal Breakfast'."""
    stem = re.sub(r"[_-]+", " ", file_path.stem)
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", stem).strip()


def parse_source_file(
    file_path: Path, nutrition_index: NutritionIndex | None = None
) -> list[Recipe]:
    """
    Read one source file (read-only) and return its parsed recipes, one per
    recipe block. Ids are left as None -- the caller decides identity.
    A block with no ingredients and no instructions isn't a recipe (a
    copyright line, a tip, a list of tags) and is left out.
    Raises on unreadable files.
    """
    meal_type = normalize_meal_type(file_path.parent.name)
    blocks = split_into_recipes(clean_lines(read_file(file_path)))
    if blocks and _QUANTITY_START_RE.match(blocks[0][0]):
        # No title line: the file starts with its first ingredient ("¾ cup
        # brown sugar" in ApplePie.txt). Name the recipe after the file.
        blocks[0] = [title_from_file_name(file_path), *blocks[0]]
    resolved_source_path = str(file_path.resolve())
    # After a file's first recipe, a block with no headings and no numbered
    # steps is a leftover piece of the recipe before it ("One Important Tip",
    # "© Example Blog", "Tips"), not a recipe of its own.
    blocks = [blocks[0], *[b for b in blocks[1:] if _has_structure(b)]] if blocks else []
    recipes = [
        parse_recipe_block(block, meal_type, file_path, resolved_source_path, nutrition_index)
        for block in blocks
    ]
    return [r for r in recipes if (r["ingredients"] or r["instructions"]) and _is_recipe_name(r)]


def _is_recipe_name(recipe: Recipe) -> bool:
    """
    False for a title that can't be a recipe's name:
    - "M(cid:603)(cid:565)..." -- PDF text whose font has no readable mapping
    - "Meat Free Keto:", "Breakfast:" -- a heading (the splitter never starts
      a recipe at such a line, so it only happens at the top of a file)
    """
    title = recipe["title"]
    return "(cid:" not in title and not title.rstrip().endswith(":")


def _has_structure(block: list[str]) -> bool:
    return any(detect_section_headers(line) or _NUMBERED_STEP_RE.match(line) for line in block[1:])


def record_written_recipe(
    by_source: SourceIndex,
    by_hash: HashIndex,
    resolved_source_path: str,
    recipe: Recipe,
    out_path: Path,
    meal_type: str,
) -> None:
    """
    Update the two indexes after a recipe's JSON was written. A recipe that was
    updated has new content, so its old hash is dropped: left in place, a
    different recipe with the old content would match it, take its id and
    overwrite it.
    """
    for old_hash in [h for h, rec in by_hash.items() if rec["id"] == recipe["id"]]:
        del by_hash[old_hash]
    record = {
        "id": recipe["id"],
        "path": out_path,
        "content_hash": recipe["content_hash"],
        "meal_type": meal_type,
    }
    by_source[(resolved_source_path, recipe["title"])] = record
    by_hash[recipe["content_hash"]] = record


def process_recipe_dir(
    recipe_dir: str | Path,
    json_recipe_dir: str | Path,
    nutrition_index: NutritionIndex | None = None,
    supported_extensions: Iterable[str] | None = None,
    *,
    contributor: str,
) -> None:
    """Ingest every recipe file under a folder into JSON files.

    Recipes are matched to those already written by source file and title or by
    content, so a rerun updates, moves or skips them instead of duplicating them.
    Source files are only read; unreadable files and invalid recipes are skipped
    with a warning.

    Args:
        recipe_dir: The folder of source recipe files.
        json_recipe_dir: Where the recipe JSON is written; created if needed.
        nutrition_index: When given, nutrition is calculated.
        supported_extensions: File types to read; the defaults when None.
        contributor: The name credited on the ingested recipes.
    """
    recipe_dir = Path(recipe_dir)
    json_recipe_dir = Path(json_recipe_dir)
    json_recipe_dir.mkdir(parents=True, exist_ok=True)

    if supported_extensions is None:
        supported_extensions = DEFAULT_SUPPORTED_EXTENSIONS

    by_source, by_hash = load_existing_index(json_recipe_dir)

    for file_path in recipe_dir.rglob("*"):
        if not is_source_candidate(file_path, supported_extensions, recipe_dir):
            continue

        try:
            recipes = parse_source_file(file_path, nutrition_index)
        except Exception as e:  # noqa: BLE001 - one bad file must not stop the whole run
            logger.warning("Skipping unreadable file %s: %s", file_path, e)
            continue

        resolved_source_path = str(file_path.resolve())
        meal_type = normalize_meal_type(file_path.parent.name)

        for recipe in recipes:
            action, recipe_id, out_path = resolve_recipe_identity(
                recipe, resolved_source_path, meal_type, json_recipe_dir, by_source, by_hash
            )

            if action == "unchanged":
                logger.info("Unchanged, skipping: %s", out_path)
                continue

            recipe["id"] = recipe_id
            recipe["contributor"] = contributor

            title = recipe.get("title", "<unknown>")

            errors = validate_recipe(recipe)
            if errors:
                logger.warning(
                    "Skipping invalid recipe %r from %s: %s",
                    title,
                    file_path,
                    "; ".join(errors),
                )
                continue

            try:
                with open(out_path, "w", encoding="utf-8") as f:
                    json.dump(recipe, f, indent=2, ensure_ascii=False)
            except OSError as e:
                logger.warning("Failed to write recipe %r from %s: %s", title, file_path, e)
                continue

            verb = {"new": "Created", "updated": "Updated", "moved": "Deduplicated"}[action]
            logger.info("%s %s", verb, out_path)

            record_written_recipe(
                by_source, by_hash, resolved_source_path, recipe, out_path, meal_type
            )


# -------------------------
# Entry point
# -------------------------
"""
Hybrid entry point:
- Config file is required (reproducibility)
- CLI args optionally override config values (developer convenience)
"""
if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Ingest recipes into JSON (config-driven with CLI overrides)"
    )

    # Config file (optional; defaults to config/config.yaml)
    parser.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG_PATH),
        help="Path to YAML config file (default: config/config.yaml)",
    )

    # Optional overrides
    parser.add_argument(
        "--recipe_dir", dest="recipe_dir", help="Override paths.recipe_dir from config"
    )

    parser.add_argument(
        "--json_recipe_dir",
        dest="json_recipe_dir",
        help="Override paths.json_recipe_dir from config",
    )

    args = parser.parse_args()

    # Load base config
    config = load_config(args.config)
    configure_logging_from_config(config)

    recipe_dir = require_dir(config, "recipe_dir", args.recipe_dir)
    json_recipe_dir = require_path(config, "json_recipe_dir", args.json_recipe_dir)
    json_recipe_dir.mkdir(parents=True, exist_ok=True)
    contributor = require_contributor(
        config, config_path=args.config
    )  # last, so a config error comes before the prompt

    # Nutrition calculation is optional: without the USDA data, ingest still runs and recipes
    # just get nutrition: null (a warning says why).
    nutrition_index = load_configured_index(config)

    supported_extensions = set(
        config.get("processing", {}).get("supported_extensions", DEFAULT_SUPPORTED_EXTENSIONS)
    )

    # Run pipeline
    logger.info("Recipe Dir: %s", recipe_dir)
    logger.info("JSON Recipe Dir: %s", json_recipe_dir)
    process_recipe_dir(
        recipe_dir=recipe_dir,
        json_recipe_dir=json_recipe_dir,
        nutrition_index=nutrition_index,
        supported_extensions=supported_extensions,
        contributor=contributor,
    )
