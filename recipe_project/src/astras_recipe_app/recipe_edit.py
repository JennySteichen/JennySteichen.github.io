"""
Adding and editing a recipe with the web form: reading the form, checking it, and building
the recipe.

Everything here works on plain dicts, so it is tested without the web app. The form
shows a recipe as text (ingredients and steps one per line); this module turns that text
back into the recipe's structure, with the same ingredient parsing as ingest.

Two kinds of problem, so a person is never stuck:
- errors stop the save: no title, no ingredient, a servings or time that isn't a number;
- warnings are said plainly but the recipe still saves: no steps, a title that looks like a
  heading or page header. Servings may always be left blank.

Nutrition is not recalculated here (the app doesn't load the USDA data), but the person can
type it in. Typed numbers replace whatever was there and are kept from then on. A calculated
nutrition record stops being true when the ingredients or servings change, so unless its
numbers were changed too it is dropped, and the page says "not available"; nutrition the
recipe itself stated is kept.
"""

import copy
import math
import re
from typing import Any

from astras_recipe_app.ingredient_parsing import (
    is_ingredient_heading,
    parse_ingredient_heading,
    parse_ingredient_line,
)
from astras_recipe_app.recipe_ingest import compute_content_hash, generate_id
from astras_recipe_app.schema_validator import validate_recipe
from astras_recipe_app.stated_nutrition import NUTRIENT_FIELDS, derive_net_carbs

FIELDS = (
    "title",
    "meal_type",
    "credit",
    "servings",
    "prep_minutes",
    "cook_minutes",
    "tags",
    "ingredients",
    "instructions",
    "notes",
)
# The nutrition part of the form. A form without these fields leaves the nutrition alone.
NUTRITION_BASIS = "nutrition_basis"
NUTRITION_FORM_FIELDS = (NUTRITION_BASIS, *(f"nutrition_{name}" for name in NUTRIENT_FIELDS))
BASES = ("serving", "recipe")
ENTERED_METHOD = "typed in by the recipe's owner"
MAX_CREDIT_CHARACTERS = 300
MAX_TITLE_WORDS_FOR_PAGE_HEADER = 3
LONG_TITLE_CHARACTERS = 80

_NO_LETTERS_RE = re.compile(r"[\W\d_]+")
_PAGE_HEADER_RE = re.compile(r"(?:page|chapter)\b", re.IGNORECASE)


def _number_text(value: float | None) -> str:
    """A number as the form shows it: 4 not 4.0; blank for none."""
    if value is None:
        return ""
    return str(int(value)) if float(value).is_integer() else str(value)


def recipe_to_form(recipe: dict[str, Any]) -> dict[str, str]:
    """The recipe as the text the form fields show."""
    ingredient_lines = [
        f"{ing['name']}:" if ing.get("kind") == "heading" else ing["raw_text"]
        for ing in recipe["ingredients"]
    ]
    time = recipe.get("time") or {}
    return {
        "title": recipe["title"],
        "meal_type": recipe["meal_type"],
        "credit": recipe.get("credit") or "",
        "servings": _number_text(recipe.get("servings")),
        "prep_minutes": _number_text(time.get("prep_minutes")),
        "cook_minutes": _number_text(time.get("cook_minutes")),
        "tags": ", ".join(recipe.get("tags") or []),
        "ingredients": "\n".join(ingredient_lines),
        "instructions": "\n".join(recipe.get("instructions") or []),
        "notes": recipe.get("notes") or "",
        **nutrition_to_form(recipe.get("nutrition")),
    }


def nutrition_to_form(nutrition: dict[str, Any] | None) -> dict[str, str]:
    """The nutrition as the form shows it, to one decimal; "serving" when there is none yet.

    Net carbs worked out from the other numbers are left blank, so that they are worked out
    again when those change.
    """
    nutrition = nutrition or {}
    amounts = nutrition.get("amounts") or {}
    derived = nutrition.get("derived_fields") or []
    form = {NUTRITION_BASIS: (nutrition.get("basis") or "") if amounts else BASES[0]}
    for name in NUTRIENT_FIELDS:
        value = None if name in derived else amounts.get(name)
        form[f"nutrition_{name}"] = _number_text(None if value is None else round(value, 1))
    return form


def _lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def _parse_number(text: str, label: str, errors: dict[str, str], key: str) -> float | None:
    """A non-negative number from the form (4, not 4.0, when it is whole), or None if blank.

    A bad entry is recorded in `errors` under `key`.
    """
    text = text.strip()
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        number = -1.0
    if number < 0 or not math.isfinite(number):  # not a usable number, or negative
        errors[key] = f"{label} should be a number, like 4. Leave it blank if you don't know."
        return None
    return int(number) if number.is_integer() else number


def _parse_nutrition(fields: dict[str, str], errors: dict[str, str]) -> dict[str, Any]:
    """The typed nutrition: its `basis` and the `amounts` filled in (none when all are blank)."""
    amounts = {}
    for name in NUTRIENT_FIELDS:
        text = fields.get(f"nutrition_{name}", "")
        number = _parse_number(text, "Each nutrition amount", errors, "nutrition")
        if number is not None:
            amounts[name] = number
    basis = fields.get(NUTRITION_BASIS)
    return {"basis": basis if amounts and basis in BASES else None, "amounts": amounts}


def parse_form(fields: dict[str, str]) -> tuple[dict[str, Any], dict[str, str]]:
    """Read the form's text fields.

    Returns:
        The cleaned values (title, servings, time, tags, ingredients as parsed entries,
        instructions, notes, and nutrition if the form had it) and the errors by field name;
        empty errors mean it can be saved.
    """
    errors: dict[str, str] = {}
    title = " ".join(fields.get("title", "").split())
    if not title:
        errors["title"] = "Every recipe needs a title."

    credit = " ".join(fields.get("credit", "").split())
    if len(credit) > MAX_CREDIT_CHARACTERS:
        errors["credit"] = (
            f"The source is too long (over {MAX_CREDIT_CHARACTERS} letters). "
            "Give the book or website and its author, not a paragraph."
        )

    section = " ".join(fields.get("meal_type", "").split())

    servings = _parse_number(fields.get("servings", ""), "Servings", errors, "servings")
    if servings == 0:
        errors["servings"] = "Servings should be at least 1. Leave it blank if you don't know."
    prep = _parse_number(fields.get("prep_minutes", ""), "Prep time", errors, "prep_minutes")
    cook = _parse_number(fields.get("cook_minutes", ""), "Cook time", errors, "cook_minutes")

    ingredients = [
        parse_ingredient_heading(line)
        if is_ingredient_heading(line)
        else parse_ingredient_line(line)
        for line in _lines(fields.get("ingredients", ""))
    ]
    if not any(ing.get("kind") != "heading" for ing in ingredients):
        errors["ingredients"] = "Add at least one ingredient, one per line."

    tags: list[str] = []
    for tag in fields.get("tags", "").split(","):
        tag = tag.strip().lower()
        if tag and tag not in tags:
            tags.append(tag)

    cleaned = {
        "title": title,
        "meal_type": section or None,
        "credit": credit or None,
        "servings": servings,
        "time": {"prep_minutes": prep, "cook_minutes": cook},
        "tags": tags,
        "ingredients": ingredients,
        "instructions": _lines(fields.get("instructions", "")),
        "notes": fields.get("notes", "").strip() or None,
    }
    if any(name in fields for name in NUTRITION_FORM_FIELDS):
        cleaned["nutrition"] = _parse_nutrition(fields, errors)
    return cleaned, errors


def new_recipe(cleaned: dict[str, Any], contributor: str) -> dict[str, Any]:
    """A new recipe from the form's cleaned values, with a new id.

    Args:
        cleaned: What `parse_form` returned, with a title and a category.
        contributor: The name credited, the person who typed it in.

    Raises:
        ValueError: The result doesn't fit the recipe schema (a bug, not a user mistake).
    """
    blank = {
        "id": generate_id(cleaned["title"]),
        "author": None,
        "contributor": contributor,
        "source": {"file_path": "typed in the app", "file_type": "form"},
    }
    return apply_edit(blank, cleaned)


def title_problem(title: str) -> str | None:
    """Why a title looks wrong (a heading, a page header, unreadable text), or None."""
    title = title.strip()
    if not title:
        return None
    if "(cid:" in title or "\ufffd" in title:
        return "The title has unreadable characters. Retype it."
    if title.endswith(":"):
        return "The title ends with a colon, like a heading. Is it the recipe's name?"
    if _NO_LETTERS_RE.fullmatch(title):
        return "The title has no letters. What is the recipe called?"
    if len(title) > LONG_TITLE_CHARACTERS:
        return "The title is very long. Is that the recipe's name, or a sentence from the page?"
    if _PAGE_HEADER_RE.match(title) and len(title.split()) <= MAX_TITLE_WORDS_FOR_PAGE_HEADER:
        return "The title looks like a page header. What is the recipe called?"
    return None


# The "?" that page_sorting.py puts for an amount it couldn't read: "? cup", "1? cups".
_UNREAD_AMOUNT_RE = re.compile(r"(?:^|[\s(\d])\?(?=[\s-])")


def warnings_for(values: dict[str, Any]) -> dict[str, str]:
    """Things worth a second look in cleaned values, by field name. They never stop a save.

    Missing servings is not one of them: most recipes in a family collection don't say, and a
    rough idea of a recipe has no amounts at all.
    """
    found: dict[str, str] = {}
    problem = title_problem(values["title"])
    if problem:
        found["title"] = problem
    if any(_UNREAD_AMOUNT_RE.search(ing["raw_text"]) for ing in values["ingredients"]):
        found["ingredients"] = (
            "Amounts that couldn't be read from the photo show as ?. Fill them in."
        )
    if not values["instructions"]:
        found["instructions"] = "There are no steps yet. Add the directions, one step per line."
    return found


def _entered_nutrition(
    old: dict[str, Any] | None, new: dict[str, Any], typed: dict[str, Any]
) -> dict[str, Any] | None:
    """The nutrition record for what the person typed, or None when they cleared it.

    Args:
        old: The record it replaces; its own wording is kept.
        new: The edited recipe, for its servings and ingredients.
        typed: The basis and amounts from `_parse_nutrition`.
    """
    amounts = dict(typed["amounts"])
    if not amounts:
        return None
    lines = [*(ing["raw_text"] for ing in new["ingredients"]), *new["instructions"]]
    net_carbs = derive_net_carbs(amounts, "\n".join(lines))
    if net_carbs is not None:
        amounts["net_carbs_g"] = net_carbs
    old = old or {}
    record = {
        "status": "entered",
        "basis": typed["basis"],
        "basis_label": old.get("basis_label") if old.get("basis") == typed["basis"] else None,
        "servings": new["servings"],
        "amounts": {name: amounts[name] for name in NUTRIENT_FIELDS if name in amounts},
        "derived_fields": [] if net_carbs is None else ["net_carbs_g"],
        "method": ENTERED_METHOD,
        "excluded_ingredients": [],
        "unmatched_ingredients": [],
    }
    if old.get("stated_text"):
        record["stated_text"] = old["stated_text"]
    return record


def _nutrition_after_edit(
    old: dict[str, Any], new: dict[str, Any], typed: dict[str, Any] | None
) -> dict[str, Any] | None:
    """Nutrition the person changed in the form replaces what was there. Otherwise, nutrition
    stated in the recipe or typed in earlier stays; a calculated record only stays if what it
    was worked out from (the ingredients and servings) is unchanged."""
    nutrition = old.get("nutrition")
    if typed is not None and typed != _parse_nutrition(nutrition_to_form(nutrition), {}):
        return _entered_nutrition(nutrition, new, typed)
    if nutrition is None or nutrition.get("status") != "calculated":
        return nutrition
    same_ingredients = [i["raw_text"] for i in old["ingredients"]] == [
        i["raw_text"] for i in new["ingredients"]
    ]
    return nutrition if same_ingredients and old.get("servings") == new["servings"] else None


def apply_edit(old: dict[str, Any], cleaned: dict[str, Any]) -> dict[str, Any]:
    """The recipe with the edited fields in place; everything else (id, owner, sources,
    adaptations...) is kept. The content hash is recomputed.

    Raises:
        ValueError: The result doesn't fit the recipe schema (a bug, not a user mistake).
    """
    recipe = copy.deepcopy(old)
    recipe["title"] = cleaned["title"]
    if cleaned["meal_type"]:  # blank keeps the category it has
        recipe["meal_type"] = cleaned["meal_type"]
    recipe["servings"] = cleaned["servings"]
    recipe["time"] = cleaned["time"]
    recipe["tags"] = cleaned["tags"]
    recipe["ingredients"] = cleaned["ingredients"]
    recipe["instructions"] = cleaned["instructions"]
    for optional in ("credit", "notes"):  # only recipes that have one carry the field
        if cleaned[optional] is not None or optional in recipe:
            recipe[optional] = cleaned[optional]
    recipe["nutrition"] = _nutrition_after_edit(old, recipe, cleaned.get("nutrition"))
    recipe["content_hash"] = compute_content_hash(recipe)
    problems = validate_recipe(recipe)
    if problems:
        raise ValueError(f"The edited recipe is invalid: {problems}")
    return recipe
