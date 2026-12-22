"""Validate externally selected menus, scale their recipes, and aggregate groceries."""

import json
import math
import re
from dataclasses import dataclass, replace
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

from astras_recipe_app.grocery_sections import (
    GroceryName,
    GrocerySections,
    grocery_name,
    load_grocery_sections,
    sort_key,
)
from astras_recipe_app.ingredient_parsing import (
    amount_range,
    parse_ingredient_line,
    without_range_note,
)

# ScaledRecipe.yield_source for a recipe printed unscaled because it gives no servings.
AS_WRITTEN = "as written"


class MealPlanError(ValueError):
    """Invalid meal-plan input or recipe data."""


@dataclass(frozen=True)
class MenuManifest:
    """The selected menu read from a manifest file: its meals, recipes and servings."""

    duration_days: int | None
    target_servings: int
    menu: dict[str, list[str]]
    # Recipes by title, as written in the manifest ("Chickpea Crepes" or
    # "Chickpea Crepes [Breakfasts]"); the dicts below are keyed by these.
    recipes: list[str]
    # Menu line -> recipes entry, or the title as written for an "(already have)" line
    # whose recipe isn't under recipes. Includes lines that are a recipe's title.
    recipe_links: dict[str, str]
    serving_overrides: dict[str, float]
    yield_override_notes: dict[str, str]
    # Menu lines that are neither a recipe nor "(already have)", read as groceries.
    menu_groceries: list[MenuGrocery]
    # recipes entries linked only from "(already have)" lines: no page, no groceries.
    already_have_recipes: list[str]
    warnings: list[str]

    @property
    def printed_recipes(self) -> list[str]:
        """The recipes entries that get a recipe page and grocery items."""
        return [entry for entry in self.recipes if entry not in self.already_have_recipes]

    @property
    def is_single_recipe(self) -> bool:
        """One menu line, and it is a recipe to make: no menu page is needed."""
        lines = {line for lines in self.menu.values() for line in lines}
        return (
            len(lines) == 1
            and len(self.printed_recipes) == 1
            and self.recipe_links.get(next(iter(lines))) == self.printed_recipes[0]
        )


@dataclass(frozen=True)
class MenuGrocery:
    """A grocery item written as a menu line, e.g. '1/3 cup raspberries per serving'."""

    line: str
    name: str
    normalized_name: str
    quantity: float | None
    unit: str | None
    per_serving: bool


@dataclass(frozen=True)
class ScaledIngredient:
    """One ingredient with its amount scaled to the menu's servings."""

    name: str
    normalized_name: str
    quantity: float | None
    unit: str | None
    notes: str | None
    kind: str | None
    quantity_max: float | None = None  # the top of a range: "2-4 Tbsp" is 2 to 4

    @property
    def middle(self) -> float | None:
        """The amount to buy: the middle of a range."""
        if self.quantity is None or self.quantity_max is None:
            return self.quantity
        return (self.quantity + self.quantity_max) / 2


@dataclass(frozen=True)
class ScaledRecipe:
    """A recipe scaled to the menu's servings, with its ingredients and scaling notes."""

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
    """One line of the grocery list: an ingredient with its total amount and store section."""

    category: str
    name: str  # the base, as written: "avocado"
    quantity: float | None
    unit: str | None
    optional: bool
    to_taste: bool
    details: tuple[str, ...] = ()  # "sliced"
    package: str | None = None  # "(15 ounce) can"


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
# Water from the tap is never bought.
_TAP_WATER_RE = re.compile(r"(?:(?:warm|cold|hot|boiling|filtered|ice|lukewarm)\s+)?water")
_ALREADY_HAVE_RE = re.compile(r"\s*\(\s*(?:already\s+)?have\s*\)", re.IGNORECASE)
_PER_SERVING_RE = re.compile(r"\s+per\s+(?:serving|person)\b\.?\s*$", re.IGNORECASE)


def already_have(line: str) -> bool:
    """True for a menu line marked '(already have)' or '(have)'."""
    return bool(_ALREADY_HAVE_RE.search(line))


def read_menu_grocery(line: str) -> MenuGrocery:
    """
    Read a menu line that isn't a recipe as a grocery item. 'per serving' (or
    'per person') at the end means the amount is multiplied by the servings;
    otherwise the amount is bought once, as written.
    """
    text = _PER_SERVING_RE.sub("", line).strip()
    parsed = parse_ingredient_line(text)
    quantity = parsed.get("quantity")
    return MenuGrocery(
        line=line,
        name=parsed.get("name") or text,
        normalized_name=parsed.get("normalized_name") or text.casefold(),
        quantity=float(quantity) if isinstance(quantity, (int, float)) else None,
        unit=parsed.get("unit"),
        per_serving=text != line.strip(),
    )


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

    duration_days = (
        _positive_integer(raw["duration_days"], "duration_days")
        if raw.get("duration_days") is not None
        else None
    )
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
    if "additional_groceries" in raw:
        raise MealPlanError(
            "additional_groceries is no longer used: write each item as a menu line "
            '(for example "1/3 cup raspberries per serving")'
        )
    if "grocery_sections" in raw:
        raise MealPlanError(
            "grocery_sections is no longer used in a menu: store sections come from "
            "config/grocery_sections.yaml (or your own file, set as "
            "paths.grocery_sections in config.yaml)"
        )
    recipes = _string_list(raw.get("recipes"), "recipes")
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

    # Each menu line once, in menu order.
    menu_lines = list(dict.fromkeys(entry for entries in menu.values() for entry in entries))
    recipe_links_raw = raw.get("recipe_links", {})
    if not isinstance(recipe_links_raw, dict):
        raise MealPlanError("recipe_links must map menu item labels to selected recipe titles")
    recipe_links: dict[str, str] = {}
    for label, title in recipe_links_raw.items():
        if not isinstance(label, str) or label not in menu_lines:
            raise MealPlanError(f"Recipe link label is not present in the menu: {label}")
        if already_have(label):
            # A recipe you already have needn't be listed under recipes.
            if not isinstance(title, str) or not title.strip():
                raise MealPlanError(f"Recipe link for {label} must be a recipe title")
            recipe_links[label] = by_key.get(_entry_key(title), title.strip())
        else:
            recipe_links[label] = selected(title, "Recipe link")

    menu_groceries: list[MenuGrocery] = []
    warnings: list[str] = []
    for line in menu_lines:
        if line in recipe_links:
            continue
        entry = by_key.get(_entry_key(_ALREADY_HAVE_RE.sub("", line)))
        if entry is not None:  # the line is a recipe's title
            recipe_links[line] = entry
        elif not already_have(line):
            grocery = read_menu_grocery(line)
            if grocery.quantity is None:
                warnings.append(
                    f"Menu line '{line}' is not a recipe and has no amount; "
                    "it is on the grocery list as written."
                )
            menu_groceries.append(grocery)

    linked_from: dict[str, list[str]] = {}
    for label, entry in recipe_links.items():
        linked_from.setdefault(entry, []).append(label)
    already_have_recipes = [
        entry
        for entry in recipes
        if entry in linked_from and all(already_have(label) for label in linked_from[entry])
    ]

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

    return MenuManifest(
        duration_days=duration_days,
        target_servings=target_servings,
        menu=menu,
        recipes=recipes,
        recipe_links=recipe_links,
        serving_overrides=serving_overrides,
        yield_override_notes=yield_override_notes,
        menu_groceries=menu_groceries,
        already_have_recipes=already_have_recipes,
        warnings=warnings,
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


# Units that add up, each family in its smallest unit: a tablespoon of salt and a teaspoon
# of salt are one line, "1 1/3 tbsp". Cups don't mix with milliliters, nor ounces with
# grams: totals in a unit nobody wrote would be harder to shop with.
_UNIT_FAMILIES = {
    "tsp": ("spoons and cups", 1),
    "tbsp": ("spoons and cups", 3),
    "fl oz": ("spoons and cups", 6),
    "cup": ("spoons and cups", 48),
    "pint": ("spoons and cups", 96),
    "quart": ("spoons and cups", 192),
    "ml": ("metric volume", 1),
    "l": ("metric volume", 1000),
    "oz": ("ounces and pounds", 1),
    "lb": ("ounces and pounds", 16),
    "g": ("metric weight", 1),
    "kg": ("metric weight", 1000),
}


def _unit_family(unit: str | None) -> str | None:
    family = _UNIT_FAMILIES.get((unit or "").casefold())
    return family[0] if family else None


def _in_smallest(quantity: float, unit: str | None) -> float:
    return quantity * _UNIT_FAMILIES[(unit or "").casefold()][1]


def _best_unit(total: float, units: set[str]) -> tuple[float, str]:
    """The total (in its family's smallest unit) in the largest of the units it was written
    in that makes at least 1 ("1 1/3 tbsp", not "1/36 cup"), or else in the smallest."""
    by_size = sorted(units, key=lambda unit: _UNIT_FAMILIES[unit.casefold()][1], reverse=True)
    for unit in by_size:
        amount = total / _UNIT_FAMILIES[unit.casefold()][1]
        if amount >= 1:
            return amount, unit
    smallest = by_size[-1]
    return total / _UNIT_FAMILIES[smallest.casefold()][1], smallest


def _is_countable(unit: str | None) -> bool:
    """Whole items (2 onions, 1 can) are bought whole, so a total is rounded up."""
    return unit is None or unit.casefold() in _DISCRETE_UNITS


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
                ScaledIngredient(name, normalized_name, None, unit, notes, kind)
            )
            continue
        if isinstance(quantity, bool) or not isinstance(quantity, (int, float)):
            raise MealPlanError(f"{title} has an invalid quantity for {name}")
        if not math.isfinite(quantity):
            raise MealPlanError(f"{title} has a non-finite quantity for {name}")

        # Counts keep their fractions here ("1/4 onion"); the grocery list rounds
        # the total up, where whole items are bought.
        calculated = Decimal(str(quantity)) * factor
        _, high = amount_range({"quantity": quantity, "raw_text": raw_text})
        top = float(Decimal(str(high)) * factor) if high is not None else None
        if top is not None:
            notes = without_range_note(notes)  # the range is shown with the amount
        scaled_ingredients.append(
            ScaledIngredient(name, normalized_name, float(calculated), unit, notes, kind, top)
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


def recipe_as_written(recipe: dict[str, Any]) -> ScaledRecipe:
    """The recipe unscaled, for one that gives no servings: amounts as written."""
    return replace(scale_recipe(recipe, 1, 1.0), yield_source=AS_WRITTEN)


def aggregate_groceries(
    recipes: list[ScaledRecipe],
    sections: GrocerySections | None = None,
    menu_groceries: list[MenuGrocery] | None = None,
    target_servings: int = 1,
) -> list[GroceryItem]:
    """
    The grocery list, by store section and then ingredient, so every line for
    the same ingredient is together. Lines with amounts in the same unit are
    added up, and so are spoons and cups (1 tbsp + 1 tsp is 1 1/3 tbsp), liters and
    milliliters, ounces and pounds, and grams and kilograms; a line without an amount
    ('avocado, sliced (optional)') is never added into one with an amount, but is
    listed next to it. Conversions between such families (cups to grams) are never
    guessed. Menu groceries marked per serving are multiplied by
    target_servings. A total in whole items (onions, cans) is rounded up: 1/4 +
    1/2 onion is 1 onion.
    """
    target_servings = _positive_integer(target_servings, "target_servings")
    sections = sections or load_grocery_sections()
    combined: dict[tuple[Any, ...], dict[str, Any]] = {}

    def add_item(
        name: GroceryName, quantity: float | None, unit: str | None, to_taste: bool
    ) -> None:
        family = _unit_family(unit) if quantity is not None else None
        unit_key = family or (unit or "").casefold()
        key = (name.key, name.package, name.form, unit_key, quantity is None)
        if family:
            quantity = _in_smallest(quantity or 0.0, unit)
        item = combined.get(key)
        if item is None:
            combined[key] = {
                "units": {unit} if family and unit else set(),
                "category": sections.section_for(name),
                "name": name.base,
                "quantity": quantity,
                "unit": unit,
                "optional": name.optional,
                "to_taste": to_taste and quantity is None,
                "details": name.details,
                "package": name.package,
                "key": name.key,
            }
            return
        if quantity is not None:
            item["quantity"] += quantity
        if family and unit:
            item["units"].add(unit)
        item["optional"] = item["optional"] and name.optional
        item["to_taste"] = item["quantity"] is None and (item["to_taste"] or to_taste)
        # Descriptions shared by every line still describe the total.
        item["details"] = tuple(d for d in item["details"] if d in name.details)

    for scaled_recipe in recipes:
        for ingredient in scaled_recipe.ingredients:
            if ingredient.kind == "heading":
                continue
            name = grocery_name(ingredient.name, ingredient.notes)
            if _TAP_WATER_RE.fullmatch(name.key):
                continue
            add_item(name, ingredient.middle, ingredient.unit, ingredient.kind == "to_taste")

    for grocery in menu_groceries or []:
        quantity = grocery.quantity
        if quantity is not None and grocery.per_serving:
            quantity *= target_servings
        add_item(grocery_name(grocery.name), quantity, grocery.unit, False)

    for item in combined.values():
        if item["units"]:  # back from the smallest unit to one that was written
            item["quantity"], item["unit"] = _best_unit(item["quantity"], item["units"])
    order = {section: index for index, section in enumerate(sections.order)}
    items = sorted(
        combined.values(),
        key=lambda item: (
            order.get(item["category"], len(order)),
            sort_key(item["key"]),
            item["key"],
            item["quantity"] is None,
            item["unit"] or "",
            item["details"],
        ),
    )
    for item in items:
        if item["quantity"] is not None and _is_countable(item["unit"]):
            item["quantity"] = float(math.ceil(round(item["quantity"], 6)))
    return [
        GroceryItem(**{k: v for k, v in item.items() if k not in ("key", "units")})
        for item in items
    ]
