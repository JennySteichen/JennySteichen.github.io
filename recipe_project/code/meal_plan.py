"""Validate externally selected menus, scale their recipes, and aggregate groceries."""

import json
import math
import re
from collections import OrderedDict
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

from ingredient_parsing import parse_ingredient_line


class MealPlanError(ValueError):
    """Invalid meal-plan input or recipe data."""


@dataclass(frozen=True)
class MenuManifest:
    duration_days: int
    target_servings: int
    menu: dict[str, list[str]]
    # Recipes by title, as written in the manifest ("Chickpea Crepes" or
    # "Chickpea Crepes [Breakfasts]"); the dicts below are keyed by these.
    recipes: list[str]
    recipe_links: dict[str, str]
    serving_overrides: dict[str, float]
    yield_override_notes: dict[str, str]
    additional_groceries: list["AdditionalGrocery"]
    grocery_sections: dict[str, list[str]]


@dataclass(frozen=True)
class AdditionalGrocery:
    name: str
    quantity_per_serving: float
    unit: str | None
    category: str


@dataclass(frozen=True)
class ScaledIngredient:
    name: str
    normalized_name: str
    quantity: float | None
    unit: str | None
    notes: str | None
    kind: str | None
    adjustment: str | None


@dataclass(frozen=True)
class ScaledRecipe:
    recipe: dict[str, Any]
    original_servings: float
    yield_source: str
    yield_note: str | None
    target_servings: int
    scale_factor: float
    ingredients: list[ScaledIngredient]
    scale_notes: list[str]


@dataclass(frozen=True)
class GroceryItem:
    category: str
    name: str
    quantity: float | None
    unit: str | None
    optional: bool
    to_taste: bool


_DISCRETE_UNITS = {
    "block",
    "can",
    "clove",
    "dash",
    "inch",
    "jar",
    "large",
    "medium",
    "package",
    "pinch",
    "small",
    "stalk",
    "stick",
}
_OPTIONAL_RE = re.compile(r"\boptional\b", re.IGNORECASE)
_OPTIONAL_SUFFIX_RE = re.compile(r"\s*\(optional\)", re.IGNORECASE)


def _positive_integer(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise MealPlanError(f"{label} must be a positive whole number")
    return value


def _string_list(value: Any, label: str, *, required: bool = False) -> list[str]:
    if value is None and not required:
        return []
    if not isinstance(value, list) or any(
        not isinstance(item, str) or not item.strip() for item in value
    ):
        raise MealPlanError(f"{label} must be a list of non-empty strings")
    if required and not value:
        raise MealPlanError(f"{label} must include at least one item")
    return [item.strip() for item in value]


def validate_manifest(raw: Any) -> MenuManifest:
    """Validate a JSON manifest and fill optional note/category fields."""
    if not isinstance(raw, dict):
        raise MealPlanError("Menu manifest must be a JSON object")

    duration_days = _positive_integer(raw.get("duration_days"), "duration_days")
    target_servings = _positive_integer(raw.get("target_servings"), "target_servings")

    menu_raw = raw.get("menu")
    if not isinstance(menu_raw, dict) or not menu_raw:
        raise MealPlanError("menu must be a non-empty object of meal names to menu-item lists")
    menu: dict[str, list[str]] = {}
    for meal, items in menu_raw.items():
        if not isinstance(meal, str) or not meal.strip():
            raise MealPlanError("Each menu section must have a non-empty name")
        menu[meal.strip()] = _string_list(items, f"menu.{meal}", required=True)

    if "recipe_ids" in raw:
        raise MealPlanError(
            "recipe_ids is no longer used: list recipes by title under recipes "
            '(for example "recipes": ["Chickpea Crepes"])'
        )
    recipes = _string_list(raw.get("recipes"), "recipes", required=True)
    by_key: dict[str, str] = {}
    for entry in recipes:
        if _entry_key(entry) in by_key:
            raise MealPlanError(f"recipes must not contain duplicates: {entry}")
        by_key[_entry_key(entry)] = entry

    def selected(value: Any, what: str) -> str:
        """The recipes entry a link or override names, by title."""
        entry = by_key.get(_entry_key(value)) if isinstance(value, str) else None
        if entry is None:
            raise MealPlanError(f"{what} references a recipe not listed under recipes: {value}")
        return entry

    menu_items = {entry for entries in menu.values() for entry in entries}
    recipe_links_raw = raw.get("recipe_links", {})
    if not isinstance(recipe_links_raw, dict):
        raise MealPlanError("recipe_links must map menu item labels to selected recipe titles")
    recipe_links: dict[str, str] = {}
    for label, title in recipe_links_raw.items():
        if not isinstance(label, str) or label not in menu_items:
            raise MealPlanError(f"Recipe link label is not present in the menu: {label}")
        recipe_links[label] = selected(title, "Recipe link")

    overrides_raw = raw.get("serving_overrides", {})
    if not isinstance(overrides_raw, dict):
        raise MealPlanError("serving_overrides must map selected recipe titles to positive yields")
    serving_overrides: dict[str, float] = {}
    for title, servings in overrides_raw.items():
        recipe_id = selected(title, "Serving-yield override")
        if (
            isinstance(servings, bool)
            or not isinstance(servings, (int, float))
            or not math.isfinite(servings)
            or servings <= 0
        ):
            raise MealPlanError(f"Serving-yield override for {recipe_id} must be a positive number")
        serving_overrides[recipe_id] = float(servings)

    yield_notes_raw = raw.get("yield_override_notes", {})
    if not isinstance(yield_notes_raw, dict):
        raise MealPlanError("yield_override_notes must map selected recipe titles to notes")
    yield_override_notes: dict[str, str] = {}
    for title, note in yield_notes_raw.items():
        recipe_id = selected(title, "Yield note")
        if recipe_id not in serving_overrides:
            raise MealPlanError(
                f"Yield note references a recipe without a serving override: {title}"
            )
        if not isinstance(note, str) or not note.strip():
            raise MealPlanError(f"Yield override note for {recipe_id} must be a non-empty string")
        yield_override_notes[recipe_id] = note.strip()

    grocery_raw = raw.get("grocery_sections", {})
    if not isinstance(grocery_raw, dict):
        raise MealPlanError(
            "grocery_sections must be an object of section names to ingredient names"
        )
    grocery_sections: dict[str, list[str]] = {}
    assigned: set[str] = set()
    for section, names in grocery_raw.items():
        if not isinstance(section, str) or not section.strip():
            raise MealPlanError("Grocery section names must be non-empty strings")
        normalized_names = _string_list(names, f"grocery_sections.{section}", required=True)
        for name in normalized_names:
            key = name.casefold()
            if key in assigned:
                raise MealPlanError(
                    f"Ingredient is assigned to more than one grocery section: {name}"
                )
            assigned.add(key)
        grocery_sections[section.strip()] = normalized_names

    additional_raw = raw.get("additional_groceries", [])
    if not isinstance(additional_raw, list):
        raise MealPlanError("additional_groceries must be a list")
    additional_groceries = []
    for entry in additional_raw:
        if not isinstance(entry, dict):
            raise MealPlanError("Each additional grocery must be an object")
        name = entry.get("name")
        quantity = entry.get("quantity_per_serving")
        unit = entry.get("unit")
        category = entry.get("category", "Other")
        if not isinstance(name, str) or not name.strip():
            raise MealPlanError("Each additional grocery must have a non-empty name")
        if (
            isinstance(quantity, bool)
            or not isinstance(quantity, (int, float))
            or not math.isfinite(quantity)
            or quantity <= 0
        ):
            raise MealPlanError(f"Additional grocery {name} needs a positive quantity_per_serving")
        if unit is not None and (not isinstance(unit, str) or not unit.strip()):
            raise MealPlanError(f"Additional grocery {name} has an invalid unit")
        if not isinstance(category, str) or not category.strip():
            raise MealPlanError(f"Additional grocery {name} has an invalid category")
        additional_groceries.append(
            AdditionalGrocery(
                name.strip(),
                float(quantity),
                unit.strip() if unit else None,
                category.strip(),
            )
        )

    return MenuManifest(
        duration_days=duration_days,
        target_servings=target_servings,
        menu=menu,
        recipes=recipes,
        recipe_links=recipe_links,
        serving_overrides=serving_overrides,
        yield_override_notes=yield_override_notes,
        additional_groceries=additional_groceries,
        grocery_sections=grocery_sections,
    )


def load_manifest(path: Path) -> MenuManifest:
    """Load and validate a JSON meal-plan manifest."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise MealPlanError(f"Invalid JSON in menu manifest {path}: {error}") from error
    except OSError as error:
        raise MealPlanError(f"Could not read menu manifest {path}: {error}") from error
    return validate_manifest(raw)


# "Tortilla Soup 2" is a numbered sibling of "Tortilla Soup" (see recipe_dedup).
_NUMBER_SUFFIX_RE = re.compile(r"\s+\d+$")
_SECTION_SUFFIX_RE = re.compile(r"^(.*?)\s*\[([^\[\]]+)\]\s*$")


def _normalized(text: str) -> str:
    return " ".join(text.split()).casefold()


def split_recipe_entry(entry: str) -> tuple[str, str | None]:
    """'Chickpea Crepes [Breakfasts]' -> ('Chickpea Crepes', 'Breakfasts')."""
    match = _SECTION_SUFFIX_RE.match(entry)
    if match:
        return match.group(1).strip(), match.group(2).strip()
    return entry.strip(), None


def _entry_key(entry: str) -> str:
    title, section = split_recipe_entry(entry)
    return _normalized(title) + (f" [{_normalized(section)}]" if section else "")


def load_recipes_by_title(
    recipe_dir: Path,
    entries: list[str],
    hidden_sections: frozenset[str] = frozenset(),
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """
    The recipe for each manifest entry, found by title, plus warnings.

    Titles match ignoring case and extra spaces, so a menu keeps working when
    the recipe folder is rebuilt and recipe ids change. "Title [Section]"
    picks the copy in that section. When a title still matches several
    recipes, a warning lists them and the copy in a section the app shows is
    used (hidden sections such as Testing or Menus last), then the first by
    section name. A warning also names numbered siblings in the same section
    ("Tortilla Soup 2" for "Tortilla Soup"): different recipes with the same
    name, so the menu's choice is worth checking.
    """
    wanted = {_entry_key(entry): split_recipe_entry(entry) for entry in entries}
    titles = {_normalized(title) for title, _ in wanted.values()}
    bases = {_NUMBER_SUFFIX_RE.sub("", title) for title in titles}
    by_title: dict[str, list[dict[str, Any]]] = {}
    by_base: dict[str, list[dict[str, Any]]] = {}
    for path in sorted(Path(recipe_dir).rglob("*.json")):
        try:
            recipe = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise MealPlanError(f"Invalid recipe JSON in {path}: {error}") from error
        except OSError as error:
            raise MealPlanError(f"Could not read recipe JSON {path}: {error}") from error
        if not isinstance(recipe, dict) or not isinstance(recipe.get("title"), str):
            continue
        key = _normalized(recipe["title"])
        if key in titles:
            by_title.setdefault(key, []).append(recipe)
        base = _NUMBER_SUFFIX_RE.sub("", key)
        if base in bases:
            by_base.setdefault(base, []).append(recipe)

    hidden = {_normalized(section) for section in hidden_sections}

    def section_of(recipe: dict[str, Any]) -> str:
        return str(recipe.get("meal_type") or "")

    def preference(recipe: dict[str, Any]) -> tuple[bool, str, str]:
        section = _normalized(section_of(recipe))
        return (section in hidden, section, str(recipe.get("id", "")))

    found: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    missing: list[str] = []
    for entry in entries:
        title, section = wanted[_entry_key(entry)]
        matches = by_title.get(_normalized(title), [])
        if section is not None:
            matches = [r for r in matches if _normalized(section_of(r)) == _normalized(section)]
        if not matches:
            missing.append(entry)
            continue
        matches = sorted(matches, key=preference)
        if len(matches) > 1:
            listed = ", ".join(section_of(r) or "no section" for r in matches)
            warnings.append(
                f"'{entry}' matches {len(matches)} recipes ({listed}); using the one in "
                f"{section_of(matches[0]) or 'no section'}. Write '{title} [Section]' to choose."
            )
        found[entry] = matches[0]
        siblings = sorted(
            {
                str(r["title"])
                for r in by_base.get(_NUMBER_SUFFIX_RE.sub("", _normalized(title)), [])
                if _normalized(section_of(r)) == _normalized(section_of(matches[0]))
                and _normalized(r["title"]) != _normalized(title)
            }
        )
        if siblings:
            warnings.append(
                f"'{entry}' is one of several {section_of(matches[0])} recipes with this name "
                f"(also {', '.join(siblings)}); check that it is the version you want."
            )

    if missing:
        raise MealPlanError(f"Recipe title(s) not found: {', '.join(missing)}")
    chosen: dict[str, str] = {}
    for entry, recipe in found.items():
        recipe_id = str(recipe.get("id"))
        if recipe_id in chosen:
            raise MealPlanError(f"'{chosen[recipe_id]}' and '{entry}' are the same recipe")
        chosen[recipe_id] = entry
    return found, warnings


def format_quantity(value: float | Decimal) -> str:
    """Format a quantity as a readable fraction when it is close to one."""
    decimal_value = Decimal(str(value))
    numerator, denominator = decimal_value.as_integer_ratio()
    reduced = Fraction(numerator, denominator).limit_denominator(16)
    whole, remainder = divmod(reduced.numerator, reduced.denominator)
    if remainder and whole:
        return f"{whole} {remainder}/{reduced.denominator}"
    if remainder:
        return f"{reduced.numerator}/{reduced.denominator}"
    return str(whole)


def _format_decimal(value: Decimal) -> str:
    return format_quantity(value)


def scale_recipe(
    recipe: dict[str, Any],
    target_servings: int,
    original_servings_override: float | None = None,
    yield_note: str | None = None,
) -> ScaledRecipe:
    """Scale ingredient quantities to the target yield without mutating source data."""
    target_servings = _positive_integer(target_servings, "target_servings")
    title = recipe.get("title", "Untitled recipe")
    original = recipe.get("servings")
    yield_source = "recipe"
    if original_servings_override is not None:
        original = original_servings_override
        yield_source = "manifest override"
    if isinstance(original, bool) or not isinstance(original, (int, float)):
        raise MealPlanError(f"{title} has no usable original serving yield or override")
    if not math.isfinite(original) or original <= 0:
        raise MealPlanError(f"{title} has no usable original serving yield or override")

    source_ingredients = recipe.get("ingredients")
    if not isinstance(source_ingredients, list):
        raise MealPlanError(f"{title} has no valid ingredient list")

    original_decimal = Decimal(str(original))
    factor = Decimal(target_servings) / original_decimal
    scaled_ingredients: list[ScaledIngredient] = []
    scale_notes: list[str] = []

    for source in source_ingredients:
        if not isinstance(source, dict):
            raise MealPlanError(f"{title} contains an invalid ingredient entry")
        name = source.get("name")
        normalized_name = source.get("normalized_name") or name
        if not isinstance(name, str) or not isinstance(normalized_name, str):
            raise MealPlanError(f"{title} contains an ingredient without a name")
        unit = source.get("unit")
        if unit is not None and not isinstance(unit, str):
            raise MealPlanError(f"{title} has an invalid unit for {name}")
        notes = source.get("notes")
        if notes is not None and not isinstance(notes, str):
            raise MealPlanError(f"{title} has invalid notes for {name}")
        kind = source.get("kind")
        if kind is not None and not isinstance(kind, str):
            raise MealPlanError(f"{title} has an invalid ingredient kind for {name}")
        quantity = source.get("quantity")
        raw_text = source.get("raw_text")
        if unit is None and isinstance(raw_text, str):
            reparsed = parse_ingredient_line(raw_text)
            if reparsed["quantity"] == quantity and reparsed["unit"]:
                name = reparsed["name"]
                normalized_name = reparsed["normalized_name"]
                unit = reparsed["unit"]
                notes = reparsed["notes"] or notes
        if quantity is None:
            if kind != "heading":
                scale_notes.append(f"{name}: amount unspecified; left as written")
            scaled_ingredients.append(
                ScaledIngredient(name, normalized_name, None, unit, notes, kind, None)
            )
            continue
        if isinstance(quantity, bool) or not isinstance(quantity, (int, float)):
            raise MealPlanError(f"{title} has an invalid quantity for {name}")
        if not math.isfinite(quantity):
            raise MealPlanError(f"{title} has a non-finite quantity for {name}")

        calculated = Decimal(str(quantity)) * factor
        adjustment = None
        if unit is None or unit.casefold() in _DISCRETE_UNITS:
            practical = calculated.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            if practical != calculated:
                adjustment = (
                    f"rounded from {_format_decimal(calculated)} to {_format_decimal(practical)}"
                )
            calculated = practical
        scaled_ingredients.append(
            ScaledIngredient(
                name,
                normalized_name,
                float(calculated),
                unit,
                notes,
                kind,
                adjustment,
            )
        )

    return ScaledRecipe(
        recipe=recipe,
        original_servings=float(original),
        yield_source=yield_source,
        yield_note=yield_note,
        target_servings=target_servings,
        scale_factor=float(factor),
        ingredients=scaled_ingredients,
        scale_notes=scale_notes,
    )


def aggregate_groceries(
    recipes: list[ScaledRecipe],
    grocery_sections: dict[str, list[str]],
    additional_groceries: list[AdditionalGrocery] | None = None,
    target_servings: int = 1,
) -> list[GroceryItem]:
    """Aggregate same-name, same-unit ingredients; never guess unit conversions."""
    target_servings = _positive_integer(target_servings, "target_servings")
    section_by_name = {
        _grocery_key(name): section for section, names in grocery_sections.items() for name in names
    }
    combined: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()

    def add_item(
        name: str,
        normalized_name: str,
        quantity: float | None,
        unit: str | None,
        category: str,
        optional: bool,
        to_taste: bool,
    ) -> None:
        key = (_grocery_key(normalized_name), (unit or "").casefold())
        if key not in combined:
            combined[key] = {
                "category": category,
                "name": normalized_name,
                "quantity": quantity,
                "unit": unit,
                "optional": optional,
                "to_taste": to_taste,
            }
            return

        item = combined[key]
        if item["quantity"] is None:
            item["quantity"] = quantity
        elif quantity is not None:
            item["quantity"] += quantity
        if item["category"] == "Other" and category != "Other":
            item["category"] = category
        if _OPTIONAL_SUFFIX_RE.sub("", item["name"]).strip() != item["name"]:
            item["name"] = name
        item["optional"] = item["optional"] and optional
        item["to_taste"] = item["quantity"] is None and (item["to_taste"] or to_taste)

    for scaled_recipe in recipes:
        for ingredient in scaled_recipe.ingredients:
            if ingredient.kind == "heading":
                continue
            key_name = _grocery_key(ingredient.normalized_name)
            if re.fullmatch(r"water(?:\s*\([^)]*\))?", key_name):
                continue
            optional = bool(_OPTIONAL_RE.search(ingredient.notes or ""))
            to_taste = ingredient.quantity is None and ingredient.kind == "to_taste"
            add_item(
                ingredient.normalized_name,
                ingredient.normalized_name,
                ingredient.quantity,
                ingredient.unit,
                section_by_name.get(key_name, "Other"),
                optional,
                to_taste,
            )

    for grocery in additional_groceries or []:
        add_item(
            grocery.name,
            grocery.name,
            grocery.quantity_per_serving * target_servings,
            grocery.unit,
            grocery.category,
            False,
            False,
        )

    return [GroceryItem(**item) for item in combined.values()]


def _grocery_key(name: str) -> str:
    """Treat optional labels as notes when matching grocery ingredients."""
    return _OPTIONAL_SUFFIX_RE.sub("", name).strip().casefold()
