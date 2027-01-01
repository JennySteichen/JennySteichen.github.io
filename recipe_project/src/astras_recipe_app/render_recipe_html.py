import json
import logging
import re
from fractions import Fraction
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from astras_recipe_app.dietary_rules import shown_tags
from astras_recipe_app.logging_utils import configure_logging_from_config

logger = logging.getLogger(__name__)

# The template sits next to this file. Recipe JSON comes from config paths.json_recipe_dir and
# the HTML pages go to paths.html_dir.
template_dir = Path(__file__).resolve().parent / "templates"


INSTRUCTION_NUM_PREFIX = re.compile(r"^\s*(step\s*)?\d+\s*[\.\)\:\-]\s*", re.IGNORECASE)

HEADING_LINE = re.compile(r"^[A-Z][A-Z\s]+:\s*$")
INSTRUCTION_NOTE_RE = re.compile(
    r"^\s*(?P<label>cooking notes?|serving suggestion|notes?|source|low[- ]carb option)"
    r"(?:\s*:\s*|\s*$)(?P<content>.*?)\s*$",
    re.IGNORECASE,
)
_NOTE_SECTION_NAMES = {
    "cooking note",
    "cooking notes",
    "low carb option",
    "low-carb option",
    "notes",
    "note",
    "serving suggestion",
    "source",
}


def build_instruction_blocks(instructions: list[str]) -> list[dict[str, str]]:
    """Sort instruction lines into steps, headings and notes for the template."""
    blocks = []
    in_note_section = False

    for line in instructions:
        line = line.strip()
        if not line:
            continue

        note_match = INSTRUCTION_NOTE_RE.match(line)
        if note_match:
            label = note_match.group("label").title()
            blocks.append({"type": "heading", "text": label})
            content = note_match.group("content").strip()
            if content:
                blocks.append({"type": "note", "text": strip_leading_step_number(content)})
            in_note_section = label.casefold() in _NOTE_SECTION_NAMES
            continue

        if HEADING_LINE.match(line):
            heading = line.rstrip(":").title()
            blocks.append({"type": "heading", "text": heading})
            in_note_section = heading.casefold() in _NOTE_SECTION_NAMES
            continue

        text = strip_leading_step_number(line)
        if in_note_section:
            blocks.append({"type": "note", "text": text})
        else:
            blocks.append({"type": "step", "text": text})

    return blocks


def strip_leading_step_number(text: str) -> str:
    """An instruction line without its leading step number."""
    return INSTRUCTION_NUM_PREFIX.sub("", text).strip()


def render_recipe_html(
    recipe_json_path: Path,
    template_dir: Path,
    output_html_path: Path,
):
    """Write one recipe JSON file as an HTML page.

    Args:
        recipe_json_path: The recipe JSON to read.
        template_dir: The folder holding the HTML template.
        output_html_path: The HTML file to write.
    """
    # Load recipe JSON
    with open(recipe_json_path, encoding="utf-8") as f:
        recipe = json.load(f)

    recipe["instruction_blocks"] = build_instruction_blocks(recipe.get("instructions", []))
    recipe["tags"] = shown_tags(recipe)

    # Set up Jinja environment
    env = Environment(loader=FileSystemLoader(template_dir), autoescape=select_autoescape(["html"]))
    env.filters["qty"] = format_quantity
    env.filters["stars"] = star_text

    template = env.get_template("recipe_html_template.html")

    html = template.render(recipe=recipe)

    output_html_path.parent.mkdir(parents=True, exist_ok=True)
    output_html_path.write_text(html, encoding="utf-8")

    logger.info("Created HTML: %s", output_html_path)


def render_all_recipes(
    recipe_json_path: Path,
    template_dir: Path,
    recipe_html_path: Path,
):
    """
    Render all recipe JSON files under recipe_json_path to HTML,
    preserving directory structure under recipe_html_path.
    """

    recipe_json_path = Path(recipe_json_path)
    recipe_html_path = Path(recipe_html_path)

    if not recipe_json_path.exists():
        raise FileNotFoundError(f"Recipe JSON path not found: {recipe_json_path}")

    for json_file in recipe_json_path.rglob("*.json"):
        # Determine relative path (e.g., Breakfast/amaranth-granola.json)
        relative_path = json_file.relative_to(recipe_json_path)

        # Replace .json with .html
        output_html = recipe_html_path / relative_path.with_suffix(".html")

        # Skip unchanged files
        if output_html.exists() and output_html.stat().st_mtime > json_file.stat().st_mtime:
            continue

        try:
            render_recipe_html(
                recipe_json_path=json_file,
                template_dir=template_dir,
                output_html_path=output_html,
            )
        except Exception:
            logger.exception("Failed to render HTML for %s", json_file)


def star_text(stars: int) -> str:
    """Filled and empty stars out of five: 3 gives three filled and two empty."""
    return "\u2605" * stars + "\u2606" * (5 - stars)


def format_quantity(q: float | None) -> str:
    """
    Format numeric quantities nicely for cooking:
    - 0.5 -> 1/2
    - 1.25 -> 1 1/4
    - 2.0 -> 2
    """
    if q is None:
        return ""

    # If it's already an int-like float, print as int
    if isinstance(q, (int,)) or (isinstance(q, float) and q.is_integer()):
        return str(int(q))

    # Convert to a reasonable cooking fraction
    frac = Fraction(q).limit_denominator(16)

    whole = frac.numerator // frac.denominator
    remainder = frac - whole

    if whole and remainder:
        return f"{whole} {remainder.numerator}/{remainder.denominator}"
    if whole and not remainder:
        return str(whole)
    return f"{frac.numerator}/{frac.denominator}"


if __name__ == "__main__":
    from astras_recipe_app.config_utils import (
        DEFAULT_CONFIG_PATH,
        load_config,
        require_dir,
        require_path,
    )

    config = load_config(DEFAULT_CONFIG_PATH)
    configure_logging_from_config(config)
    render_all_recipes(
        require_dir(config, "json_recipe_dir"),
        template_dir,
        require_path(config, "html_dir"),
    )
