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


class MealPlanError(ValueError):
    """Invalid meal-plan input or recipe data."""


@dataclass(frozen=True)
class MenuManifest:
    duration_days: int
    target_servings: int
    menu: dict[str, list[str]]
    recipe_ids: list[str]
    serving_overrides: dict[str, float]
    batch_prep: list[str]
    daily_assembly: list[str]
    grocery_sections: dict[str, list[str]]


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

    recipe_ids = _string_list(raw.get("recipe_ids"), "recipe_ids", required=True)
    if not recipe_ids:
        raise MealPlanError("recipe_ids must include at least one recipe")
    if len(set(recipe_ids)) != len(recipe_ids):
        raise MealPlanError("recipe_ids must not contain duplicates")

    overrides_raw = raw.get("serving_overrides", {})
    if not isinstance(overrides_raw, dict):
        raise MealPlanError("serving_overrides must map selected recipe ids to positive yields")
    serving_overrides: dict[str, float] = {}
    for recipe_id, servings in overrides_raw.items():
        if not isinstance(recipe_id, str) or recipe_id not in recipe_ids:
            raise MealPlanError(
                f"Serving-yield override references an unselected recipe: {recipe_id}"
            )
        if (
            isinstance(servings, bool)
            or not isinstance(servings, (int, float))
            or not math.isfinite(servings)
            or servings <= 0
        ):
            raise MealPlanError(f"Serving-yield override for {recipe_id} must be a positive number")
        serving_overrides[recipe_id] = float(servings)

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

    return MenuManifest(
        duration_days=duration_days,
        target_servings=target_servings,
        menu=menu,
        recipe_ids=recipe_ids,
        serving_overrides=serving_overrides,
        batch_prep=_string_list(raw.get("batch_prep"), "batch_prep"),
        daily_assembly=_string_list(raw.get("daily_assembly"), "daily_assembly"),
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


def load_selected_recipes(recipe_dir: Path, recipe_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Find recipes by their JSON id, rejecting missing or ambiguous matches."""
    wanted = set(recipe_ids)
    found: dict[str, dict[str, Any]] = {}
    for path in Path(recipe_dir).rglob("*.json"):
        try:
            recipe = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise MealPlanError(f"Invalid recipe JSON in {path}: {error}") from error
        except OSError as error:
            raise MealPlanError(f"Could not read recipe JSON {path}: {error}") from error
        if not isinstance(recipe, dict):
            continue
        recipe_id = recipe.get("id")
        if isinstance(recipe_id, str) and recipe_id in wanted:
            if recipe_id in found:
                raise MealPlanError(
                    f"Recipe id is not unique in the recipe collection: {recipe_id}"
                )
            found[recipe_id] = recipe

    missing = wanted - found.keys()
    if missing:
        raise MealPlanError(f"Recipe id(s) not found: {', '.join(sorted(missing))}")
    return found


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
    recipe: dict[str, Any], target_servings: int, original_servings_override: float | None = None
) -> ScaledRecipe:
    """Scale ingredient quantities to the target yield without mutating source data."""
    target_servings = _positive_integer(target_servings, "target_servings")
    title = recipe.get("title", "Untitled recipe")
    original = recipe.get("servings")
    yield_source = "recipe"
    if original_servings_override is not None:
        original = original_servings_override
        yield_source = "user override"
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
        target_servings=target_servings,
        scale_factor=float(factor),
        ingredients=scaled_ingredients,
        scale_notes=scale_notes,
    )


def aggregate_groceries(
    recipes: list[ScaledRecipe], grocery_sections: dict[str, list[str]]
) -> list[GroceryItem]:
    """Aggregate same-name, same-unit ingredients; never guess unit conversions."""
    section_by_name = {
        name.casefold(): section for section, names in grocery_sections.items() for name in names
    }
    combined: OrderedDict[tuple[str, str, bool], dict[str, Any]] = OrderedDict()
    for scaled_recipe in recipes:
        for ingredient in scaled_recipe.ingredients:
            if ingredient.kind == "heading":
                continue
            key_name = ingredient.normalized_name.casefold()
            missing_amount = ingredient.quantity is None
            key = (key_name, (ingredient.unit or "").casefold(), missing_amount)
            optional = bool(_OPTIONAL_RE.search(ingredient.notes or ""))
            to_taste = missing_amount and ingredient.kind == "to_taste"
            if key not in combined:
                combined[key] = {
                    "category": section_by_name.get(key_name, "Other"),
                    "name": ingredient.normalized_name,
                    "quantity": ingredient.quantity,
                    "unit": ingredient.unit,
                    "optional": optional,
                    "to_taste": to_taste,
                }
            else:
                item = combined[key]
                if ingredient.quantity is not None:
                    item["quantity"] += ingredient.quantity
                item["optional"] = item["optional"] and optional
                item["to_taste"] = item["to_taste"] or to_taste

    return [GroceryItem(**item) for item in combined.values()]
