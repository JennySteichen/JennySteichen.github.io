import argparse
import hashlib
import json
import re
import uuid
from pathlib import Path

import pdfplumber
import pytesseract
from docx import Document
from odf import teletype
from odf.namespaces import TEXTNS
from odf.opendocument import load as load_odt
from PIL import Image
from slugify import slugify

from calculate_nutrition import calculate_recipe_nutrition, load_or_build_index
from config_utils import load_config
from dietary_rules import infer_dietary_tags
from formatting_utils import normalize_meal_type
from ingredient_parsing import parse_ingredient_line
from read_file_utils import convert_doc_to_text, read_text_file_safely
from schema_validator import validate_recipe

# Used when config.yaml has no processing.supported_extensions key.
DEFAULT_SUPPORTED_EXTENSIONS = {".docx", ".doc", ".txt", ".odt", ".pdf", ".png", ".jpg", ".jpeg"}

# Loaded config. The CLI below sets it; other entry points that call read_file()
# (e.g. recipe_dedup.py) must set it too, since .doc and image readers need
# paths.libreoffice / paths.tesseract from it.
config: dict = {}


# -------------------------
# Utility helpers
# -------------------------


def generate_id(title):
    return f"{slugify(title, max_length=60)}-{uuid.uuid4().hex[:8]}"


def compute_content_hash(recipe):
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


def load_existing_index(json_recipe_dir):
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
            print(f"WARNING: Skipping unreadable existing JSON {json_path}: {e}")
            continue

        try:
            content_hash = existing.get("content_hash") or compute_content_hash(existing)
        except (KeyError, TypeError) as e:
            print(f"WARNING: Skipping malformed existing JSON {json_path}: {e}")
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


def clean_lines(text):
    # "﻿" is a byte-order mark some editors put at the start of a file;
    # it's invisible but isn't whitespace, so strip() alone keeps it.
    text = text.replace("﻿", "")
    return [line.strip() for line in text.splitlines() if line.strip()]


# "Title: Almond Milk" / "RECIPE: Mush" -- an explicit title label, used by
# recipe-program exports and the recipe .txt templates.
_TITLE_LABEL_RE = re.compile(r"^(?:title|recipe)\s*:\s*(?=\S)", re.IGNORECASE)


# "Page 6", "Page 3 of 47" -- page numbers from PDFs, never titles.
_PAGE_LINE_RE = re.compile(r"^page\s+\d+\b", re.IGNORECASE)


def is_labeled_title(line):
    return bool(_TITLE_LABEL_RE.match(line))


# "Sprouted Mung Lentils2006-03-28T00:00:00Source: Sulaksnha Devi" -- an .odt
# date field (and whatever follows it) glued onto the recipe name.
_GLUED_TIMESTAMP_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}.*$")


def clean_title(line):
    """The recipe name without a 'Title:'/'RECIPE:' label or a glued-on date field."""
    return _GLUED_TIMESTAMP_RE.sub("", _TITLE_LABEL_RE.sub("", line)).strip()


def detect_section_headers(line):
    headers = {
        "ingredients": ["ingredients"],
        "instructions": ["instructions", "directions", "method"],
    }
    for section, keywords in headers.items():
        if any(line.lower().startswith(k) for k in keywords):
            return section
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


def parse_servings(line):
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


def read_docx(path):
    doc = Document(path)
    return "\n".join(p.text for p in doc.paragraphs)


_ODT_TEXT_BLOCKS = {(TEXTNS, "p"), (TEXTNS, "h")}


def read_odt(path):
    """
    Text of every paragraph *and heading*, in document order. Recipe titles
    are usually headings, so reading paragraphs alone loses the title.
    """
    doc = load_odt(path)
    lines = []

    def walk(node):
        for child in node.childNodes:
            if getattr(child, "qname", None) in _ODT_TEXT_BLOCKS:
                lines.append(teletype.extractText(child))
            else:
                walk(child)

    walk(doc.text)
    return "\n".join(lines)


def read_pdf(path):
    with pdfplumber.open(path) as pdf:
        pages = [page.extract_text() or "" for page in pdf.pages]
    return "\n".join(pages)


def read_image(path):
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


def read_file(path):
    ext = path.suffix.lower()

    # --- Legacy Word: always convert to text ---
    if ext == ".doc":
        soffice_path = Path(config["paths"]["libreoffice"])
        return convert_doc_to_text(path, soffice_path)

    # --- Modern Word: try normal parsing first ---
    if ext == ".docx":
        try:
            return read_docx(path)
        except Exception as e:
            print(
                f"WARNING: Failed to parse DOCX normally, "
                f"falling back to text conversion: {path}\n"
                f"Reason: {e}"
            )
            soffice_path = Path(config["paths"]["libreoffice"])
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


def split_into_recipes(lines):
    """
    Heuristic:
    - New recipe starts at a title-like line
    - Title = short line, title case, and not a section header / servings /
      metadata label (e.g. "Instructions" is never a title)
    - A split only happens once the current block has reached its
      instructions section, so a Title-Case line inside an ingredient list
      can't cut a recipe in half.
    - An explicitly labeled title ("Title: X", "RECIPE: X") always starts a
      new recipe, whatever its capitalization. Lines before it that have no
      recipe sections yet (e.g. "SOURCE: ...") belong to that recipe.
    """
    recipes = []
    current = []

    def looks_like_title(line):
        return (
            len(line) < 80
            and any(c.isalpha() for c in line)  # not a "---" separator
            and line == line.title()
            and not line.endswith((".", ":"))  # "Main Preparation:" is a label
            and not _PAGE_LINE_RE.match(line)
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

    def has_instructions_section(block):
        # True once the block has an instructions header followed by at
        # least one actual instruction line (a "---" separator isn't one).
        seen_header = False
        for line in block:
            if detect_section_headers(line) == "instructions":
                seen_header = True
            elif seen_header and any(c.isalpha() for c in line):
                return True
        return False

    def has_any_section(block):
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


def parse_recipe_block(block, meal_type, source_path, resolved_source_path, nutrition_index=None):
    title = clean_title(block[0]) or block[0]

    ingredients = []
    instructions = []

    current_section = None
    servings = None

    for line in block[1:]:
        line_servings = parse_servings(line)
        if line_servings is not None:
            if servings is None:
                servings = line_servings
            continue

        section = detect_section_headers(line)
        if section:
            current_section = section
            continue

        if current_section == "ingredients":
            ingredients.append(parse_ingredient_line(line))

        elif current_section == "instructions":
            instructions.append(line)

    recipe = {
        # Placeholder; overwritten once we know whether this is a new
        # recipe or an update/move of an existing one (see process_recipe_dir).
        "id": None,
        "title": title,
        "author": None,
        "contributor": "Jenny Steichen",
        "meal_type": meal_type,
        "source": {"file_path": resolved_source_path, "file_type": source_path.suffix[1:]},
        "servings": servings,
        "time": {"prep_minutes": None, "cook_minutes": None},
        "ingredients": ingredients,
        "instructions": instructions,
        "tags": [],
        "nutrition": None,
    }
    recipe["tags"] = infer_dietary_tags(recipe)
    if nutrition_index is not None:
        recipe["nutrition"] = calculate_recipe_nutrition(recipe, nutrition_index)
    recipe["content_hash"] = compute_content_hash(recipe)

    return recipe


# -------------------------
# Main processing pipeline
# -------------------------


def resolve_recipe_identity(
    recipe, resolved_source_path, meal_type, json_recipe_dir, by_source, by_hash
):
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
                print(f"WARNING: Failed to remove stale JSON {moved['path']}: {e}")
            out_path = new_path
        return "moved", moved["id"], out_path

    meal_dir = json_recipe_dir / meal_type
    meal_dir.mkdir(parents=True, exist_ok=True)
    new_id = generate_id(recipe["title"])
    return "new", new_id, meal_dir / f"{new_id}.json"


def is_source_candidate(file_path: Path, supported_extensions) -> bool:
    """True for a file ingest should read: a supported type and not an editor lock file."""
    # "~$" files are Word/LibreOffice lock files left behind by an open
    # document, not real recipe content.
    return file_path.suffix.lower() in supported_extensions and not file_path.name.startswith("~$")


def parse_source_file(file_path: Path, nutrition_index=None) -> list[dict]:
    """
    Read one source file (read-only) and return its parsed recipes, one per
    recipe block. Ids are left as None -- the caller decides identity.
    Raises on unreadable files.
    """
    meal_type = normalize_meal_type(file_path.parent.name)
    blocks = split_into_recipes(clean_lines(read_file(file_path)))
    resolved_source_path = str(file_path.resolve())
    return [
        parse_recipe_block(block, meal_type, file_path, resolved_source_path, nutrition_index)
        for block in blocks
    ]


def process_recipe_dir(
    recipe_dir, json_recipe_dir, nutrition_index=None, supported_extensions=None
):
    recipe_dir = Path(recipe_dir)
    json_recipe_dir = Path(json_recipe_dir)
    json_recipe_dir.mkdir(parents=True, exist_ok=True)

    if supported_extensions is None:
        supported_extensions = DEFAULT_SUPPORTED_EXTENSIONS

    by_source, by_hash = load_existing_index(json_recipe_dir)

    for file_path in recipe_dir.rglob("*"):
        if not is_source_candidate(file_path, supported_extensions):
            continue

        try:
            recipes = parse_source_file(file_path, nutrition_index)
        except Exception as e:
            print(f"WARNING: Skipping unreadable file {file_path}: {e}")
            continue

        resolved_source_path = str(file_path.resolve())
        meal_type = normalize_meal_type(file_path.parent.name)

        for recipe in recipes:
            action, recipe_id, out_path = resolve_recipe_identity(
                recipe, resolved_source_path, meal_type, json_recipe_dir, by_source, by_hash
            )

            if action == "unchanged":
                print(f"Unchanged, skipping: {out_path}")
                continue

            recipe["id"] = recipe_id

            title = recipe.get("title", "<unknown>")

            errors = validate_recipe(recipe)
            if errors:
                print(f"WARNING: Skipping invalid recipe '{title}' from {file_path}:")
                for err in errors:
                    print(f"  - {err}")
                continue

            try:
                with open(out_path, "w", encoding="utf-8") as f:
                    json.dump(recipe, f, indent=2, ensure_ascii=False)
            except OSError as e:
                print(f"WARNING: Failed to write recipe '{title}' from {file_path}: {e}")
                continue

            verb = {"new": "Created", "updated": "Updated", "moved": "Deduplicated"}[action]
            print(f"{verb} {out_path}")

            record = {
                "id": recipe["id"],
                "path": out_path,
                "content_hash": recipe["content_hash"],
                "meal_type": meal_type,
            }
            by_source[(resolved_source_path, recipe["title"])] = record
            by_hash[recipe["content_hash"]] = record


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

    # Config file (optional; defaults to config.yaml alongside this script)
    parser.add_argument(
        "--config", default="config.yaml", help="Path to YAML config file (default: config.yaml)"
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

    # Apply overrides (if provided)
    if args.recipe_dir:
        config["paths"]["recipe_dir"] = args.recipe_dir

    if args.json_recipe_dir:
        config["paths"]["json_recipe_dir"] = args.json_recipe_dir

    # Final validation (important after overrides)
    recipe_dir = Path(config["paths"]["recipe_dir"])
    json_recipe_dir = Path(config["paths"]["json_recipe_dir"])

    if not recipe_dir.exists():
        raise FileNotFoundError(f"recipe_dir does not exist: {recipe_dir}")

    json_recipe_dir.mkdir(parents=True, exist_ok=True)

    # Nutrition calculation is optional: if the FDC dump isn't configured
    # or isn't present, ingest still runs -- recipes just get
    # nutrition: null, same as before this feature existed.
    nutrition_index = None
    nutritional_db_dir = config["paths"].get("nutritional_db_dir")
    if nutritional_db_dir:
        nutritional_db_dir = Path(nutritional_db_dir)
        if nutritional_db_dir.exists():
            cache_path = Path(config["paths"].get("nutrition_index_cache", "nutrition_index.json"))
            print(f"Loading nutrition index (cached at {cache_path})...")
            nutrition_index = load_or_build_index(nutritional_db_dir, cache_path)
            print(f"Nutrition index ready: {len(nutrition_index['foods'])} foods.")
        else:
            print(
                f"WARNING: nutritional_db_dir does not exist ({nutritional_db_dir}); "
                "skipping nutrition calculation."
            )
    else:
        print(
            "WARNING: paths.nutritional_db_dir not set in config; skipping nutrition calculation."
        )

    supported_extensions = set(
        config.get("processing", {}).get("supported_extensions", DEFAULT_SUPPORTED_EXTENSIONS)
    )

    # Run pipeline
    print(f"Recipe Dir: {recipe_dir}")
    print(f"JSON Recipe Dir: {json_recipe_dir}")
    process_recipe_dir(
        recipe_dir=recipe_dir,
        json_recipe_dir=json_recipe_dir,
        nutrition_index=nutrition_index,
        supported_extensions=supported_extensions,
    )
