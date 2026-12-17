"""
Merging two recipes of the same contributor into one, with the person choosing.

Two copies of a dish are rarely just alike: one says `salt` and `oil`, the other says
`1 tsp salt` and `2 Tbsp oil`. A merge that keeps one copy and drops the other loses the
better lines, so the merge page shows both recipes side by side and the person picks, field
by field and ingredient by ingredient, what the one merged recipe says.

This module lines the two recipes up and turns the person's picks into form text; the form
checks (recipe_edit) and saving are the same as for an edit. It works on plain dicts, so it is
tested without the web app. Ratings, photos and deleting the other recipe are the database's
job (webapp_db.merge_recipes).

Sides are called `left` (the recipe the person started from, which is kept) and `right` (the
other one, which is deleted once the merge is saved).
"""

import copy
import re
from typing import Any

from astras_recipe_app.ingredient_parsing import (
    is_ingredient_heading,
    parse_ingredient_heading,
    parse_ingredient_line,
)
from astras_recipe_app.recipe_edit import recipe_to_form
from astras_recipe_app.recipe_ingest import compute_content_hash
from astras_recipe_app.schema_validator import validate_recipe

LEFT, RIGHT, BOTH, NONE = "left", "right", "both", "none"

# The form fields that are one value: the person takes the left's or the right's.
FIELDS = (
    ("title", "Title"),
    ("meal_type", "Category"),
    ("credit", "Source"),
    ("servings", "Servings"),
    ("prep_minutes", "Prep minutes"),
    ("cook_minutes", "Cook minutes"),
    ("tags", "Tags"),
    ("instructions", "Directions"),
    ("notes", "Notes"),
)
# Fields where taking both makes sense: tags are joined, notes follow one another.
BOTH_FIELDS = frozenset({"tags", "notes"})

_NOT_PART_OF_THE_FOOD_RE = re.compile(
    r",?\s*(?:or\s+)?to taste\b"
    r"|\s+for\s+(?:frying|serving|greasing|the pan|garnish)\b"
    r"|\boptional\b",
    re.IGNORECASE,
)


def _blank(text: str) -> bool:
    return not text.strip()


def field_rows(left: dict[str, Any], right: dict[str, Any]) -> list[dict[str, Any]]:
    """One row for each single-value field, for the side-by-side page.

    Each row has the field's `name` and `label`, the two texts, whether they are `same`,
    whether `both` is allowed, and the `default` pick: the left's, unless it is empty and the
    right's isn't; both for tags and notes that differ, so nothing is lost without a choice.
    """
    left_form, right_form = recipe_to_form(left), recipe_to_form(right)
    rows = []
    for name, label in FIELDS:
        a, b = left_form[name].strip(), right_form[name].strip()
        default = LEFT
        if _blank(a) and not _blank(b):
            default = RIGHT
        elif name in BOTH_FIELDS and a != b and not _blank(a) and not _blank(b):
            default = BOTH
        rows.append(
            {
                "name": name,
                "label": label,
                "left": a,
                "right": b,
                "same": a == b,
                "both": name in BOTH_FIELDS,
                "default": default,
            }
        )
    return rows


def _food_key(line: str) -> str:
    """What an ingredient line is, for lining up copies of it: `salt to taste` and
    `1 tsp salt` are both `salt`."""
    if is_ingredient_heading(line):
        return "heading:" + parse_ingredient_heading(line)["name"].casefold()
    name = parse_ingredient_line(line)["normalized_name"]
    return " ".join(_NOT_PART_OF_THE_FOOD_RE.sub(" ", name).split()).casefold()


def _has_amount(line: str) -> bool:
    return not is_ingredient_heading(line) and parse_ingredient_line(line)["quantity"] is not None


def _same_line(a: str, b: str) -> bool:
    return " ".join(a.casefold().split()) == " ".join(b.casefold().split())


def ingredient_rows(left: dict[str, Any], right: dict[str, Any]) -> list[dict[str, Any]]:
    """The two ingredient lists lined up, one row for each ingredient.

    A row holds the `left` and `right` line (None when only the other recipe has it) and a
    `default` pick. Lines that are the same appear once. Lines for the same food (matched by
    name: `salt` and `1 tsp salt`) share a row, and the default is the one with an amount.
    An ingredient only one recipe has is kept by default, so nothing is dropped unseen; the
    person can leave it out. A line the right has that matches nothing goes after the row of
    the line before it.
    """
    left_lines = recipe_to_form(left)["ingredients"].splitlines()
    right_lines = recipe_to_form(right)["ingredients"].splitlines()
    left_keys = [_food_key(line) for line in left_lines]
    taken: set[int] = set()

    def find(line: str) -> int | None:
        """The index of the still unmatched left line this right line pairs with."""
        key = _food_key(line)
        free = [i for i in range(len(left_lines)) if i not in taken]
        for matches in (
            lambda i: _same_line(left_lines[i], line),
            lambda i: left_keys[i] == key,
            # `vegetable oil` for `oil`: the same last word, except for group headings.
            lambda i: (
                not key.startswith("heading:")
                and left_keys[i].rsplit(" ", 1)[-1] == key.rsplit(" ", 1)[-1]
            ),
        ):
            for i in free:
                if matches(i):
                    return i
        return None

    rows = [{"left": line, "right": None, "same": False, "default": LEFT} for line in left_lines]
    only_right: dict[int, list[str]] = {}  # after which left row each unmatched line goes
    after = -1
    for line in right_lines:
        i = find(line)
        if i is None:
            only_right.setdefault(after, []).append(line)
            continue
        taken.add(i)
        rows[i]["right"] = line
        rows[i]["same"] = _same_line(left_lines[i], line)
        if not rows[i]["same"] and _has_amount(line) and not _has_amount(left_lines[i]):
            rows[i]["default"] = RIGHT
        after = i

    ordered = [
        {"left": None, "right": line, "same": False, "default": RIGHT}
        for line in only_right.get(-1, [])
    ]
    for i, row in enumerate(rows):
        ordered.append(row)
        ordered.extend(
            {"left": None, "right": line, "same": False, "default": RIGHT}
            for line in only_right.get(i, [])
        )
    return ordered


def picks_from(
    fields: dict[str, str], left: dict[str, Any], right: dict[str, Any]
) -> tuple[dict[str, str], list[str]]:
    """The person's picks from the posted form: (a field name -> side, an ingredient row's
    pick in order). A missing or unknown pick is the row's default."""
    chosen: dict[str, str] = {}
    for row in field_rows(left, right):
        allowed = {LEFT, RIGHT, *([BOTH] if row["both"] else [])}
        pick = fields.get(f"pick_{row['name']}", "")
        chosen[row["name"]] = pick if pick in allowed else row["default"]
    ingredients = []
    for i, row in enumerate(ingredient_rows(left, right)):
        allowed = {NONE}
        if row["left"] is not None:
            allowed.add(LEFT)
        if row["right"] is not None and not row["same"]:
            allowed.update({RIGHT, *([BOTH] if row["left"] is not None else [])})
        pick = fields.get(f"ing_{i}", "")
        ingredients.append(pick if pick in allowed else row["default"])
    return chosen, ingredients


def _join(a: str, b: str, name: str) -> str:
    """Both sides of a field: tags are joined with commas, notes follow one another."""
    if _blank(a) or _same_line(a, b):
        return b if _blank(a) else a
    if _blank(b):
        return a
    return f"{a}, {b}" if name == "tags" else f"{a}\n\n{b}"


def merged_form(
    left: dict[str, Any],
    right: dict[str, Any],
    chosen: dict[str, str],
    ingredient_picks: list[str],
) -> dict[str, str]:
    """The picks as the text fields of the edit form, ready for `recipe_edit.parse_form`."""
    left_form, right_form = recipe_to_form(left), recipe_to_form(right)
    values: dict[str, str] = {}
    for name, _ in FIELDS:
        pick = chosen[name]
        if pick == BOTH:
            values[name] = _join(left_form[name], right_form[name], name)
        else:
            values[name] = (left_form if pick == LEFT else right_form)[name]

    lines: list[str] = []
    for row, pick in zip(ingredient_rows(left, right), ingredient_picks, strict=True):
        if pick in (LEFT, BOTH) and row["left"] is not None:
            lines.append(row["left"])
        takes_right = pick == RIGHT or (pick == BOTH and not row["same"])
        if takes_right and row["right"] is not None:
            lines.append(row["right"])
    values["ingredients"] = "\n".join(lines)
    return values


def with_sources(edited: dict[str, Any], other: dict[str, Any]) -> dict[str, Any]:
    """The edited recipe with the other's source files added to its own (where each came from
    isn't something a person picks), the hash recomputed and the schema checked.

    Raises:
        ValueError: The result doesn't fit the recipe schema (a bug, not a user mistake).
    """
    merged = copy.deepcopy(edited)
    refs = list(merged.get("sources") or [])
    if merged.get("source"):
        refs.insert(0, merged["source"])
    for ref in [*(other.get("sources") or []), *([other["source"]] if other.get("source") else [])]:
        refs.append(ref)
    sources: list[dict[str, Any]] = []
    seen: set[str] = set()
    for ref in refs:
        if ref["file_path"] not in seen:
            seen.add(ref["file_path"])
            sources.append(ref)
    if len(sources) > 1 or "sources" in merged:
        merged["sources"] = sources
    merged["content_hash"] = compute_content_hash(merged)
    problems = validate_recipe(merged)
    if problems:
        raise ValueError(f"The merged recipe is invalid: {problems}")
    return merged
