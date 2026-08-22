import json
import re
import uuid
import yaml
from pathlib import Path
from slugify import slugify
import argparse
from pathlib import Path

from docx import Document
from odf import text, teletype
from odf.opendocument import load as load_odt
import pdfplumber

from config_utils import *
from formatting_utils import *
from read_file_utils import *
from dietary_rules import *
from schema_validator import validate_recipe


SUPPORTED_EXTENSIONS = {".docx", ".doc", ".txt",".odt", ".pdf"}


# -------------------------
# Utility helpers
# -------------------------

def generate_id(title):
    return f"{slugify(title, max_length=60)}-{uuid.uuid4().hex[:8]}"


def clean_lines(text):
    return [line.strip() for line in text.splitlines() if line.strip()]


def detect_section_headers(line):
    headers = {
        "ingredients": ["ingredients"],
        "instructions": ["instructions", "directions", "method"],
    }
    for section, keywords in headers.items():
        if any(line.lower().startswith(k) for k in keywords):
            return section
    return None


# -------------------------
# File readers
# -------------------------

def read_docx(path):
    doc = Document(path)
    return "\n".join(p.text for p in doc.paragraphs)


def read_odt(path):
    doc = load_odt(path)
    paragraphs = doc.getElementsByType(text.P)
    return "\n".join(teletype.extractText(p) for p in paragraphs)


def read_pdf(path):
    with pdfplumber.open(path) as pdf:
        pages = [page.extract_text() or "" for page in pdf.pages]
    return "\n".join(pages)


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

    raise ValueError(f"Unsupported file type: {path}")


# -------------------------
# Recipe extraction
# -------------------------

def split_into_recipes(lines):
    """
    Heuristic:
    - New recipe starts at a title-like line
    - Title = short line, no punctuation, title case
    """
    recipes = []
    current = []

    def looks_like_title(line):
        return (
            len(line) < 80
            and line == line.title()
            and not line.lower().startswith(("author:", "source:", "serving"))
        )
    
    def has_recipe_structure(block):
        joined = " ".join(block).lower()
        return any(
            kw in joined
            for kw in ("ingredients", "directions", "instructions", "method")
        )

    for line in lines:
        if looks_like_title(line):
            # Only split if current block already looks like a recipe
            if current and has_recipe_structure(current):
                recipes.append(current)
                current = [line]
            else:
                current.append(line)
        else:
            current.append(line)

    if current:
        recipes.append(current)

    return recipes


def parse_recipe_block(block, meal_type, source_path):
    title = block[0]

    ingredients = []
    instructions = []

    current_section = None

    for line in block[1:]:
        section = detect_section_headers(line)
        if section:
            current_section = section
            continue

        if current_section == "ingredients":
            ingredients.append(parse_ingredient_line(line))

        elif current_section == "instructions":
            instructions.append(line)

    recipe = {
        "id": generate_id(title),
        "title": title,
        "author": None,
        "source": None,
        "contributor": "Jenny Steichen",
        "meal_type": meal_type,
        "source": {
            "file_path": str(source_path),
            "file_type": source_path.suffix[1:]
        },
        "servings": None,
        "time": {
            "prep_minutes": None,
            "cook_minutes": None
        },
        "ingredients": ingredients,
        "instructions": instructions,
        "tags": [],
        "nutrition": None
    }
    recipe["tags"] = infer_dietary_tags(recipe)

    return recipe


# -------------------------
# Main processing pipeline
# -------------------------

def process_recipe_dir(recipe_dir, json_recipe_dir):
    recipe_dir = Path(recipe_dir)
    json_recipe_dir = Path(json_recipe_dir)
    json_recipe_dir.mkdir(parents=True, exist_ok=True)

    for file_path in recipe_dir.rglob("*"):
        if file_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue

        if file_path.name.startswith("~$"):
            # Word/LibreOffice lock file left behind by an open document,
            # not real recipe content.
            continue

        try:
            meal_type = normalize_meal_type(file_path.parent.name)
            text = read_file(file_path)
            lines = clean_lines(text)
            recipe_blocks = split_into_recipes(lines)
        except Exception as e:
            print(f"WARNING: Skipping unreadable file {file_path}: {e}")
            continue

        for block in recipe_blocks:
            recipe = parse_recipe_block(block, meal_type, file_path)

            errors = validate_recipe(recipe)
            if errors:
                print(f"WARNING: Skipping invalid recipe '{recipe.get('title', '<unknown>')}' from {file_path}:")
                for err in errors:
                    print(f"  - {err}")
                continue

            meal_dir = json_recipe_dir / meal_type
            meal_dir.mkdir(parents=True, exist_ok=True)

            out_path = meal_dir / f"{recipe['id']}.json"
            try:
                with open(out_path, "w", encoding="utf-8") as f:
                    json.dump(recipe, f, indent=2, ensure_ascii=False)
            except OSError as e:
                print(f"WARNING: Failed to write recipe '{recipe.get('title', '<unknown>')}' from {file_path}: {e}")
                continue

            print(f"Created {out_path}")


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
        "--config",
        default="config.yaml",
        help="Path to YAML config file (default: config.yaml)"
    )

    # Optional overrides
    parser.add_argument(
        "--recipe_dir",
        dest="recipe_dir",
        help="Override paths.recipe_dir from config"
    )

    parser.add_argument(
        "--json_recipe_dir",
        dest="json_recipe_dir",
        help="Override paths.json_recipe_dir from config"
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


    # Run pipeline
    print(f"Recipe Dir: {recipe_dir}")
    print(f"JSON Recipe Dir: {json_recipe_dir}")
    process_recipe_dir(
        recipe_dir=recipe_dir,
        json_recipe_dir=json_recipe_dir
    )
