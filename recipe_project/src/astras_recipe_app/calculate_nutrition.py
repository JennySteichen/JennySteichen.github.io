"""
Nutrition calculation against the local USDA FoodData Central (FDC) dump.

Builds (and caches) a small lookup index of SR Legacy + Foundation Foods --
the generic, unbranded USDA reference foods, as opposed to Branded Food
products -- from the full FDC CSV export. Foods the recipes use that those
don't have come from food_addendum.yaml, each with its source. Then for
each recipe:

  match each ingredient's name against that index (a reviewed alias from
  food_aliases.yaml, or an exact match, never similarity -- see find_food())
  -> convert its parsed quantity/unit to grams (weight units exactly, volume
     units only through that food's own FDC portion weight)
  -> scale that food's per-100g nutrients to the ingredient's grams
  -> sum across ingredients; per serving when servings are known, otherwise
     for the whole recipe

All or nothing: an ingredient that can't be confidently matched or converted
is listed in `unmatched_ingredients` and the recipe's status is
"unavailable" with no amounts -- a total missing an ingredient would be
wrong, and showing nothing is better than showing a wrong number. Amounts
the cook decides ("salt to taste") are left out on purpose and listed in
`excluded_ingredients` instead.
"""

import csv
import json
import logging
import re
from collections.abc import Container
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from astras_recipe_app.config_utils import CONFIG_DIR, ConfigError, require_existing_files
from astras_recipe_app.ingredient_parsing import middle_amount

logger = logging.getLogger(__name__)

# One food in the index, and the whole index, as the JSON cache stores them.
Food = dict[str, Any]
NutritionIndex = dict[str, Any]

# -------------------------
# FDC nutrient IDs we care about, mapped to this project's schema field
# names. See nutrient.csv in the FDC dump for the full list.
# -------------------------
FDC_NUTRIENT_IDS = {
    1008: "calories_kcal",
    1005: "carbohydrates_g",
    1079: "fiber_g",
    1086: "sugar_alcohols_g",
    1003: "protein_g",
    1004: "fat_g",
    1258: "saturated_fat_g",
    1093: "sodium_mg",
}

# The nutrients a calculated record reports: the USDA ones plus net carbs,
# which are worked out from them (carbohydrates - fiber - sugar alcohols).
CALCULATED_FIELDS = (*FDC_NUTRIENT_IDS.values(), "net_carbs_g")

# Inferred values for a nutrient a USDA food has no value for -- the only
# cases where a missing value is not treated as unknown:
# - Sugar alcohols: no SR Legacy or Foundation food records them (checked
#   2026-12-11: 0 of 8,157). Plain foods contain essentially none; they come
#   from sweeteners such as erythritol, which have no USDA entry, so a recipe
#   using one is already "unavailable".
# - Fiber, when the food records 0 g carbohydrate: fiber is part of
#   carbohydrate, so it must be 0 too (oils, most meats, eggs).


def _per_100g(food_entry: Food, field: str) -> float | None:
    """The food's amount of `field` per 100 g, or None when it isn't known."""
    value = food_entry["per_100g"].get(field)
    if value is not None:
        return value
    if field == "sugar_alcohols_g":
        return 0.0
    if field == "fiber_g" and food_entry["per_100g"].get("carbohydrates_g") == 0:
        return 0.0
    return None


# Reviewed ingredient name -> USDA food matches (see find_food).
DEFAULT_ALIAS_PATH = CONFIG_DIR / "food_aliases.yaml"

# Foods the recipes use that SR Legacy and Foundation don't have, each with
# its source (see food_addendum.yaml). Their ids start with ADDENDUM_PREFIX.
DEFAULT_ADDENDUM_PATH = CONFIG_DIR / "food_addendum.yaml"
ADDENDUM_PREFIX = "addendum:"

# Bump when build_nutrition_index() output changes, so an old cache is rebuilt.
# 2: SR Legacy portions read from modifier text; count units; new nutrients.
INDEX_VERSION = 2

METHOD = (
    "USDA FoodData Central (SR Legacy + Foundation, plus food_addendum.yaml) per-ingredient lookup"
)

# Ingredient kinds that are never counted: list headings, and amounts left to
# the cook (salt to taste, optional garnish), which go in the footnote.
NOT_COUNTED_KINDS = {"heading"}
EXCLUDED_KINDS = {"to_taste"}

# Units with an exact gram equivalent -- no per-food data needed.
WEIGHT_UNIT_GRAMS = {
    "g": 1.0,
    "kg": 1000.0,
    "oz": 28.3495,
    "lb": 453.592,
}

# Volume units in milliliters. A volume is converted through the matched
# food's own FDC portion weight ("1 cup, chopped" = 160 g of onion): any of
# its volume portions gives that food's grams per mL, since 1 cup is exactly
# 16 tbsp. There is deliberately no generic density fallback -- 1 cup of
# flour, honey and oil weigh very different amounts, so without the food's
# own weight the amount is unknown.
VOLUME_UNIT_ML = {
    "cup": 236.588,
    "tbsp": 14.7868,
    "tsp": 4.92892,
    "fl oz": 29.5735,
    "ml": 1.0,
    "l": 1000.0,
    "pint": 473.176,
    "quart": 946.353,
}

# Count units: a weight only from the matched food's own FDC portion ("1
# clove" of garlic = 3 g, "1 large" egg = 50 g).
COUNT_UNITS = {
    "large",
    "medium",
    "small",
    "clove",
    "slice",
    "stick",
    "stalk",
    "leaf",
    "head",
    "block",
}

# A whole item counted without a size ("2 carrots", "1 onion", "3 eggs") is
# that food's USDA "medium" portion, except where the usual recipe convention
# differs. Keyed by the first word of the matched food's USDA description.
# A food with no such portion stays unknown.
DEFAULT_COUNT_SIZE = "medium"
DEFAULT_COUNT_SIZE_BY_FOOD = {
    "egg": "large",  # recipes assume large eggs (USDA "Egg, whole, raw, fresh": 1 large = 50 g)
    "curry": "leaf",  # "21 curry leaves": the leaf weight in food_addendum.yaml
}

# Portion units as FDC writes them -- measure_unit.csv names (Foundation
# Foods) or the start of the portion's "modifier" text (SR Legacy, where every
# measure_unit_id is 9999 "undetermined": "cup, chopped", "medium (2-1/2\" dia)",
# "cloves") -- mapped to this project's units.
_PORTION_UNIT_NAMES = {
    **dict.fromkeys(["cup", "cups"], "cup"),
    **dict.fromkeys(["tbsp", "tablespoon", "tablespoons"], "tbsp"),
    **dict.fromkeys(["tsp", "teaspoon", "teaspoons"], "tsp"),
    **dict.fromkeys(["fl oz"], "fl oz"),
    **dict.fromkeys(["ml", "milliliter", "milliliters"], "ml"),
    **dict.fromkeys(["l", "liter", "liters"], "l"),
    **dict.fromkeys(["pint", "pints"], "pint"),
    **dict.fromkeys(["quart", "quarts"], "quart"),
    **dict.fromkeys(["large"], "large"),
    **dict.fromkeys(["medium"], "medium"),
    **dict.fromkeys(["small"], "small"),
    **dict.fromkeys(["clove", "cloves"], "clove"),
    **dict.fromkeys(["slice", "slices"], "slice"),
    **dict.fromkeys(["stick", "sticks"], "stick"),
    **dict.fromkeys(["stalk", "stalks"], "stalk"),
    **dict.fromkeys(["leaf", "leaves"], "leaf"),
    **dict.fromkeys(["head", "heads"], "head"),
}


def portion_unit(text: str | None) -> tuple[str | None, bool]:
    """
    This project's unit for an FDC portion name or modifier, or None:
    "cup, chopped" -> "cup", "medium (2-1/2\" dia)" -> "medium", "cloves" ->
    "clove", "fl oz" -> "fl oz", "lemon yields" -> None.
    Returns (unit, plain): plain is True when the text is the unit alone, with
    no preparation or size note.
    """
    text = (text or "").strip().lower()
    if text.startswith("fl oz"):
        unit, head = "fl oz", "fl oz"
    else:
        first = re.match(r"[a-z]+", text)
        if not first:
            return None, False
        head = first.group(0)
        unit = _PORTION_UNIT_NAMES.get(head)
    if unit is None:
        return None, False
    return unit, text == head


# food_category.csv ids for categories that are composite/prepared dishes
# rather than a plain ingredient (a "food_category_id" a recipe ingredient
# should basically never resolve to). Used only to break ties when a name
# matches candidates in both a plain-ingredient category and one of these
# -- e.g. "cinnamon" token-matches both "Spices, cinnamon, ground" (Spices
# and Herbs) and "Bread, cinnamon" (Baked Products); the plain-ingredient
# category should win even though "Bread, cinnamon" happens to be shorter.
COMPOSITE_CATEGORY_IDS = {
    6,  # Soups, Sauces, and Gravies
    14,  # Beverages
    18,  # Baked Products
    19,  # Sweets
    21,  # Fast Foods
    22,  # Meals, Entrees, and Side Dishes
    23,  # Snacks
    24,  # American Indian/Alaska Native Foods
    25,  # Restaurant Foods
}

STOPWORDS = {"and", "with", "of", "the", "a", "in", "or"}


# Plurals the one-letter rule gets wrong ("leave" is what the ingredient
# parser makes of "leaves").
_IRREGULAR_PLURALS = {"leaves": "leaf", "leave": "leaf", "halves": "half", "loaves": "loaf"}


def _tokenize(text: str) -> set[str]:
    """
    Lowercase word tokens with a light, deliberately crude singularization
    (strip one trailing 's' on words > 3 letters) so "raisins" and "raisin"
    -- or "Apples" and "apple" -- compare equal without pulling in a real
    stemmer.
    """
    tokens = set()
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        if word in STOPWORDS:
            continue
        if word in _IRREGULAR_PLURALS:
            word = _IRREGULAR_PLURALS[word]
        elif len(word) > 4 and word.endswith("oes"):  # potatoes, tomatoes
            word = word[:-2]
        elif len(word) > 3 and word.endswith("s"):
            word = word[:-1]
        tokens.add(word)
    return tokens


# -------------------------
# Index building (slow, one-time; result is cached to disk)
# -------------------------


def _wanted_fdc_ids(fdc_dir: Path) -> dict[str, str]:
    """fdc_id -> data_type for SR Legacy + Foundation foods (generic,
    unbranded reference data -- not Branded Food products)."""
    wanted = {}

    with open(fdc_dir / "sr_legacy_food.csv", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            wanted[row["fdc_id"]] = "sr_legacy"

    with open(fdc_dir / "foundation_food.csv", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            wanted[row["fdc_id"]] = "foundation"

    return wanted


def _descriptions(fdc_dir: Path, wanted_ids: Container[str]) -> dict[str, tuple[str, int | None]]:
    """fdc_id -> (description, category_id), streamed from the large food.csv."""
    descriptions = {}
    with open(fdc_dir / "food.csv", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            fdc_id = row["fdc_id"]
            if fdc_id not in wanted_ids:
                continue
            category_id = int(row["food_category_id"]) if row["food_category_id"] else None
            descriptions[fdc_id] = (row["description"], category_id)
    return descriptions


def _portions(fdc_dir: Path, wanted_ids: Container[str]) -> dict[str, dict[str, float]]:
    """
    fdc_id -> {unit: grams per unit}, from the per-food portion weights FDC
    recorded ("1 cup, chopped" = 160 g of onion, "1 clove" = 3 g of garlic).
    Foundation Foods name the unit in measure_unit_id; SR Legacy -- most of
    the index -- leaves that "undetermined" (9999) and writes the unit at the
    start of the portion's modifier text instead.

    A food can record several portions for one unit ("cup, chopped" 160 g,
    "cup, sliced" 115 g): the plain one ("cup") wins if there is one,
    otherwise the first recorded -- not an average or a guess at which
    preparation the recipe means.
    """
    unit_names = {}
    with open(fdc_dir / "measure_unit.csv", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            unit_names[row["id"]] = row["name"]

    portions = {}
    plain_units = {}
    with open(fdc_dir / "food_portion.csv", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            fdc_id = row["fdc_id"]
            if fdc_id not in wanted_ids:
                continue
            unit, plain = portion_unit(unit_names.get(row["measure_unit_id"], ""))
            if unit is None:
                unit, plain = portion_unit(row["modifier"])
            if unit is None:
                continue
            try:
                amount = float(row["amount"])
                gram_weight = float(row["gram_weight"])
            except TypeError, ValueError:
                continue
            if amount <= 0 or gram_weight <= 0:
                continue

            food_portions = portions.setdefault(fdc_id, {})
            food_plain = plain_units.setdefault(fdc_id, set())
            if unit not in food_portions or (plain and unit not in food_plain):
                food_portions[unit] = gram_weight / amount
            if plain:
                food_plain.add(unit)

    return portions


def _nutrients_per_100g(fdc_dir: Path, wanted_ids: Container[str]) -> dict[str, dict[str, float]]:
    """fdc_id -> {schema_field_name: amount_per_100g}, streamed from the
    very large food_nutrient.csv (millions of rows across all FDC foods)."""
    nutrients = {}
    with open(fdc_dir / "food_nutrient.csv", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            fdc_id = row["fdc_id"]
            if fdc_id not in wanted_ids:
                continue
            try:
                nutrient_id = int(row["nutrient_id"])
            except ValueError:
                continue
            field = FDC_NUTRIENT_IDS.get(nutrient_id)
            if field is None:
                continue
            try:
                amount = float(row["amount"])
            except TypeError, ValueError:
                continue
            nutrients.setdefault(fdc_id, {})[field] = amount
    return nutrients


def build_nutrition_index(fdc_dir: str | Path) -> NutritionIndex:
    """
    Build the in-memory nutrition index from the raw FDC CSV export.
    Slow (streams a couple GB of CSV) -- callers should use
    load_or_build_index() to cache the result instead of calling this
    directly on every run.
    """
    fdc_dir = Path(fdc_dir)
    wanted_ids = _wanted_fdc_ids(fdc_dir)
    descriptions = _descriptions(fdc_dir, wanted_ids)
    portions = _portions(fdc_dir, wanted_ids)
    nutrients = _nutrients_per_100g(fdc_dir, wanted_ids)

    foods = []
    for fdc_id, (description, category_id) in descriptions.items():
        per_100g = nutrients.get(fdc_id)
        if not per_100g:
            # No usable nutrient data for this food -- can't contribute to
            # a recipe total, so leave it out of the matchable index.
            continue
        foods.append(
            {
                "fdc_id": fdc_id,
                "description": description,
                "category_id": category_id,
                "per_100g": per_100g,
                "portions": portions.get(fdc_id, {}),
            }
        )

    return {"version": INDEX_VERSION, "foods": foods}


def require_reviewed_food_files() -> None:
    """Stop if the reviewed food aliases or the addendum are missing from beside config.yaml.

    Raises:
        ConfigError: A file is missing. Left out silently, every reviewed match would be lost
            and recipes would quietly lose their nutrition.
    """
    require_existing_files(DEFAULT_ALIAS_PATH, DEFAULT_ADDENDUM_PATH)


def nutrition_paths(config: dict[str, Any]) -> tuple[Path | None, Path | None]:
    """The USDA folder and the nutrition index cache named in the config; either may be None.

    The cache setting is required whenever the USDA folder is set: it says where the index, which
    is slow to build from the USDA files, is stored and found again.

    Raises:
        ConfigError: `paths.nutritional_db_dir` is set but `paths.nutrition_index_cache` is not.
    """
    paths = config["paths"]
    fdc_setting = paths.get("nutritional_db_dir")
    cache_setting = paths.get("nutrition_index_cache")
    if fdc_setting and not cache_setting:
        raise ConfigError(
            "paths.nutrition_index_cache is not configured; it is required whenever "
            "paths.nutritional_db_dir is set (it says where the built nutrition index is stored)"
        )
    return (
        Path(fdc_setting) if fdc_setting else None,
        Path(cache_setting) if cache_setting else None,
    )


def load_configured_index(config: dict[str, Any]) -> NutritionIndex | None:
    """The nutrition index the config describes, or None when nutrition cannot be calculated.

    Nutrition is optional: with no USDA folder and no cache file, the commands that use it carry
    on and recipes get no calculated nutrition. A warning says why.

    Raises:
        ConfigError: A USDA folder is set without a cache setting, or a reviewed food file is
            missing from beside config.yaml.
    """
    fdc_dir, cache = nutrition_paths(config)
    if cache is None:  # no folder either: nutrition_paths requires a cache when a folder is set
        logger.warning("paths.nutritional_db_dir is not set; skipping nutrition calculation.")
        return None
    if not (cache.exists() or (fdc_dir is not None and fdc_dir.exists())):
        logger.warning(
            "No nutrition index at %s and no USDA folder to build it from (%s); "
            "skipping nutrition calculation.",
            cache,
            fdc_dir or "paths.nutritional_db_dir is not set",
        )
        return None
    require_reviewed_food_files()
    logger.info("Loading nutrition index (cached at %s)...", cache)
    index = load_or_build_index(fdc_dir, cache)
    logger.info("Nutrition index ready: %s foods.", len(index["foods"]))
    return index


def load_or_build_index(
    fdc_dir: str | Path | None,
    cache_path: str | Path,
    force_rebuild: bool = False,
    alias_path: str | Path = DEFAULT_ALIAS_PATH,
    addendum_path: str | Path = DEFAULT_ADDENDUM_PATH,
) -> NutritionIndex:
    """Load the nutrition index from its cache, or build and cache it.

    The cache is rebuilt when `force_rebuild` is set, the file is missing, or it was
    written by an older INDEX_VERSION.

    Args:
        fdc_dir: Folder with the USDA FoodData Central CSV files; may be None while a usable
            cache exists.
        cache_path: Where the built index is stored as JSON.
        force_rebuild: Ignore any existing cache.
        alias_path: Reviewed ingredient-to-food matches (YAML).
        addendum_path: Nutrition for foods USDA doesn't have (YAML).

    Returns:
        The index: the foods, their nutrients and portions, and the aliases.

    Raises:
        ValueError: The cache has to be built but `fdc_dir` is None.
    """
    cache_path = Path(cache_path)

    index = None
    if not force_rebuild and cache_path.exists():
        with open(cache_path, encoding="utf-8") as f:
            index = json.load(f)
        if index.get("version") != INDEX_VERSION:
            index = None  # built by older code (fewer nutrients or portions): rebuild
    if index is None:
        if fdc_dir is None:
            raise ValueError(
                "No usable nutrition cache and no USDA folder: set paths.nutritional_db_dir"
            )
        index = build_nutrition_index(fdc_dir)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(index, f)

    # The addendum is added after the cache is written, so editing it never
    # needs a rebuild.
    index["foods"] = [*index["foods"], *load_addendum(addendum_path)]

    # Token sets are cheap to recompute (a few thousand short strings) and
    # aren't worth persisting in the cache file, so they're added in
    # memory every load rather than baked into build_nutrition_index().
    for food in index["foods"]:
        food["_tokens"] = _tokenize(food["description"])
    index["_by_id"] = {food["fdc_id"]: food for food in index["foods"]}
    index["_aliases"] = load_aliases(alias_path)

    return index


# -------------------------
# Per-recipe calculation
# -------------------------


# Words a USDA description can add to an ingredient's name and still mean
# the plain food ("Garlic, raw" for "garlic"; "spice" is the head of every
# "Spices, ..." entry). Anything else -- "dehydrated", "substitute",
# "smoked" -- makes the food something more specific than the recipe said.
# "fresh" is not neutral: "basil" alone could be fresh or dried, which
# weigh very differently, so it goes to review instead of "Basil, fresh".
NEUTRAL_WORDS = {"raw", "spice"}

# Words the ingredient parser moves from the name to its notes but that say
# which food it is ("dried basil", "ground ginger"); they are put back for
# matching (see match_name()).
IDENTITY_WORDS = {"dried", "dehydrated", "fresh", "ground"}

# Words in an ingredient's name that a USDA description needn't repeat:
# "fresh garlic" is "Garlic, raw", "ground black pepper" is "Spices,
# pepper, black". When the description does have them they count as said.
OPTIONAL_NAME_WORDS = {"fresh", "ground"}

# Exact matches that disagree by more than this on calories or a macronutrient
# per 100 g are different foods: the name is ambiguous ("flour").
AMBIGUITY_FIELDS = {"calories_kcal": 10.0, "carbohydrates_g": 1.0, "protein_g": 1.0, "fat_g": 1.0}
AMBIGUITY_TOLERANCE = 0.10


@dataclass
class FoodMatch:
    """How an ingredient name matched the index (see find_food)."""

    food: Food | None
    reason: str  # "alias", "exact", "ambiguous", "no exact match", "no match"
    candidates: list[Food] = field(default_factory=list)  # closest foods, best first


def load_addendum(path: str | Path = DEFAULT_ADDENDUM_PATH) -> list[Food]:
    """
    The addendum foods as index entries. Every entry needs a description, a
    value for each USDA nutrient (FDC_NUTRIENT_IDS) -- null when the source
    doesn't report it, which is then shown as not known -- its portion
    weights in grams, and the source of those numbers; a malformed entry is
    an error, not a guess.
    """
    path = Path(path)
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    foods = []
    for key, entry in raw.items():
        where = f"{path.name}: {key}"
        if not entry.get("description") or not entry.get("source"):
            raise ValueError(f"{where} needs a description and a source")
        per_100g = entry.get("per_100g") or {}
        missing = [name for name in FDC_NUTRIENT_IDS.values() if name not in per_100g]
        if missing:
            raise ValueError(f"{where} has no value for {', '.join(missing)}")
        # null is allowed: the source doesn't report it, so it's shown as not known.
        if not all(
            isinstance(per_100g[name], (int, float, type(None)))
            for name in FDC_NUTRIENT_IDS.values()
        ):
            raise ValueError(f"{where} has a nutrient value that isn't a number or null")
        portions = entry.get("portions") or {}
        if not all(isinstance(grams, (int, float)) and grams > 0 for grams in portions.values()):
            raise ValueError(f"{where} has a portion that isn't a positive weight in grams")
        foods.append(
            {
                "fdc_id": ADDENDUM_PREFIX + key,
                "description": entry["description"],
                "category_id": None,
                "per_100g": {name: per_100g[name] for name in FDC_NUTRIENT_IDS.values()},
                "portions": portions,
                "source": entry["source"],
                "negligible": bool(entry.get("negligible")),
            }
        )
    return foods


def load_aliases(path: str | Path = DEFAULT_ALIAS_PATH) -> dict[frozenset[str], dict[str, Any]]:
    """
    The reviewed name -> USDA food table: {token set of the name: entry}.
    Each entry pins one fdc_id; its description is kept alongside so a
    reviewer can read the file and so a stale id is caught (see
    alias_problems()).
    """
    path = Path(path)
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    return {frozenset(_tokenize(name)): {"name": name, **entry} for name, entry in raw.items()}


def alias_problems(
    aliases: dict[frozenset[str], dict[str, Any]], index: NutritionIndex
) -> list[str]:
    """Alias entries whose fdc_id isn't in the index or names a different food."""
    by_id = {food["fdc_id"]: food for food in index["foods"]}
    problems = []
    for entry in aliases.values():
        food = by_id.get(str(entry["fdc_id"]))
        if food is None:
            problems.append(f"{entry['name']}: fdc_id {entry['fdc_id']} is not in the index")
        elif food["description"] != entry["description"]:
            problems.append(
                f"{entry['name']}: fdc_id {entry['fdc_id']} is {food['description']!r}, "
                f"not {entry['description']!r}"
            )
    return problems


def _extra_words(food: Food, query_tokens: set[str]) -> set[str]:
    return food["_tokens"] - query_tokens - NEUTRAL_WORDS


def _missing_core(food: Food) -> int:
    return sum(food["per_100g"].get(name) is None for name in AMBIGUITY_FIELDS)


def _tie_break(food: Food) -> tuple[int, bool, int, str]:
    """Plainest first: a food with all core nutrients, a plain-ingredient
    category, then the fewest words."""
    return (
        _missing_core(food),
        food["category_id"] in COMPOSITE_CATEGORY_IDS,
        len(food["_tokens"]),
        food["description"],
    )


def _differ(foods: list[Food]) -> bool:
    """True if the foods disagree on calories or a macronutrient per 100 g
    (comparing the values they record; a missing value is not a disagreement)."""
    for name, floor in AMBIGUITY_FIELDS.items():
        known = [v for v in (food["per_100g"].get(name) for food in foods) if v is not None]
        if len(known) > 1 and max(known) - min(known) > max(
            floor, AMBIGUITY_TOLERANCE * max(known)
        ):
            return True
    return False


def find_food(normalized_name: str | None, index: NutritionIndex) -> FoodMatch:
    """
    The USDA food for an ingredient name, or why there isn't one. Never the
    closest-sounding food: an ingredient that doesn't match exactly is left
    unknown and listed for review (nutrition_review.py), where a reviewed
    alias can be added.

    1. A reviewed alias (food_aliases.yaml, loaded into index["_aliases"]).
    2. An exact match: a food whose description has every word of the name
       and nothing more than NEUTRAL_WORDS ("Onions, raw" for "onion").
       Several exact matches are fine when they agree on calories and
       macronutrients (the plainest is used); otherwise the name is ambiguous.
    """
    query_tokens = _tokenize(normalized_name or "")
    if not query_tokens:
        return FoodMatch(None, "no match")

    alias = index.get("_aliases", {}).get(frozenset(query_tokens))
    if alias is not None:
        food = index.get("_by_id", {}).get(str(alias["fdc_id"]))
        if food is not None:
            return FoodMatch(food, "alias", [food])

    required = query_tokens - OPTIONAL_NAME_WORDS
    if not required:
        return FoodMatch(None, "no match")
    candidates = [food for food in index["foods"] if required <= food["_tokens"]]
    if not candidates:
        return FoodMatch(None, "no match")
    candidates.sort(key=lambda food: (len(_extra_words(food, query_tokens)), *_tie_break(food)))

    exact = [food for food in candidates if not _extra_words(food, query_tokens)]
    if not exact:
        return FoodMatch(None, "no exact match", candidates[:5])
    if len(exact) > 1 and _differ(exact):
        return FoodMatch(None, "ambiguous", exact[:5])
    return FoodMatch(min(exact, key=_tie_break), "exact", candidates[:5])


def match_food(normalized_name: str | None, index: NutritionIndex) -> tuple[Food | None, int]:
    """(food or None, number of candidates considered) -- see find_food()."""
    match = find_food(normalized_name, index)
    return match.food, len(match.candidates)


# Words that can go with "water" and still mean plain water, which has no
# calories or macronutrients: any amount of it is known to add nothing.
_PLAIN_WATER_WORDS = {
    "water",
    "warm",
    "cold",
    "hot",
    "boiling",
    "ice",
    "iced",
    "filtered",
    "lukewarm",
    "tap",
    "fresh",
    "room",
    "temperature",
    "approximately",
    "about",
    "more",
    "extra",
}


def is_plain_water(name: str | None) -> bool:
    """'water', 'warm water', 'water (approximately)' -- not 'coconut water'."""
    tokens = _tokenize(name or "")
    return "water" in tokens and tokens <= _PLAIN_WATER_WORDS


def _default_count_size(food_entry: Food) -> str:
    first_word = re.match(r"[a-z]+", food_entry["description"].lower())
    key = first_word.group(0) if first_word else ""
    return DEFAULT_COUNT_SIZE_BY_FOOD.get(key, DEFAULT_COUNT_SIZE)


def convert_to_grams(quantity: float | None, unit: str | None, food_entry: Food) -> float | None:
    """
    Grams of the matched food for a parsed quantity/unit, or None when it
    can't be converted reliably:
    - weight units convert exactly;
    - volume units through any of the food's own FDC volume portions;
    - count units ("clove", "large") through the food's portion of that name;
    - a bare count ("2 carrots") through the food's default-size portion
      (see DEFAULT_COUNT_SIZE);
    - anything else (no quantity, "can", "pinch", no matching portion) is None.
    """
    if quantity is None:
        return None
    portions = food_entry["portions"]

    if unit is None:
        per_item = portions.get(_default_count_size(food_entry))
        return None if per_item is None else quantity * per_item

    if unit in WEIGHT_UNIT_GRAMS:
        return quantity * WEIGHT_UNIT_GRAMS[unit]

    if unit in VOLUME_UNIT_ML:
        if unit in portions:
            return quantity * portions[unit]
        for known, ml in VOLUME_UNIT_ML.items():
            if known in portions:
                grams_per_ml = portions[known] / ml
                return quantity * VOLUME_UNIT_ML[unit] * grams_per_ml
        return None

    if unit in COUNT_UNITS and unit in portions:
        return quantity * portions[unit]

    return None


def _round_or_none(value: float | None) -> float | None:
    return None if value is None else round(value, 2)


def _record(
    status: str,
    servings: float | None,
    amounts: dict[str, float | None] | None,
    excluded: list[str],
    unmatched: list[str],
) -> dict[str, Any]:
    basis = None if status == "unavailable" else "serving" if servings else "recipe"
    return {
        "status": status,
        "basis": basis,
        "basis_label": None,
        "servings": servings,
        "amounts": amounts,
        "derived_fields": ["net_carbs_g"] if amounts else [],
        "method": METHOD,
        "excluded_ingredients": excluded,
        "unmatched_ingredients": unmatched,
    }


@dataclass
class IngredientCheck:
    """What one ingredient contributes, or why it can't (see check_ingredient)."""

    status: str  # "not counted", "excluded", "zero", "ok", "unknown"
    food: Food | None = None
    grams: float | None = None
    reason: str | None = None  # for "unknown": why, in words for the review report
    match: FoodMatch | None = None


def match_name(ingredient: dict) -> str:
    """The name to look up: the normalized name plus any IDENTITY_WORDS the
    parser moved out of it ("1 tsp dried basil" -> "dried basil")."""
    name = ingredient.get("normalized_name") or ingredient.get("name") or ""
    have = _tokenize(name)
    said = re.findall(r"[a-z]+", (ingredient.get("name") or "").lower())
    extra = [word for word in dict.fromkeys(said) if word in IDENTITY_WORDS and word not in have]
    return " ".join([*extra, name]) if extra else name


def check_ingredient(ingredient: dict, index: NutritionIndex) -> IngredientCheck:
    """
    How one ingredient counts toward a recipe's nutrition: not at all (a list
    heading), left out on purpose (to taste), known to add nothing (water, or
    an addendum food marked negligible), a matched food and its grams, or
    unknown with the reason.
    """
    kind = ingredient.get("kind")
    if kind in NOT_COUNTED_KINDS:
        return IngredientCheck("not counted")
    if kind in EXCLUDED_KINDS:
        return IngredientCheck("excluded")
    name = ingredient.get("normalized_name") or ingredient.get("name")
    if is_plain_water(name):
        return IngredientCheck("zero")

    match = find_food(match_name(ingredient), index)
    if match.food is None:
        return IngredientCheck("unknown", reason=match.reason, match=match)
    if match.food.get("negligible"):
        return IngredientCheck("zero", food=match.food, match=match)
    quantity, unit = middle_amount(ingredient), ingredient.get("unit")
    grams = convert_to_grams(quantity, unit, match.food)
    if grams is None:
        if quantity is None:
            reason = "no amount"
        elif unit is None:
            reason = f"no USDA {_default_count_size(match.food)} weight"
        else:
            reason = f"no USDA weight for {unit}"
        return IngredientCheck("unknown", food=match.food, reason=reason, match=match)
    return IngredientCheck("ok", food=match.food, grams=grams, match=match)


def calculate_recipe_nutrition(recipe: dict, index: NutritionIndex) -> dict[str, Any]:
    """
    The recipe's calculated nutrition record (see the module docstring):
    status "calculated" with amounts per serving -- or per whole recipe when
    servings aren't known -- only if every counted ingredient was matched
    and converted; otherwise status "unavailable" with no amounts.
    """
    servings = recipe.get("servings") or None
    excluded = []
    unmatched = []
    totals = {field: 0.0 for field in FDC_NUTRIENT_IDS.values()}
    # A nutrient a matched food has no value for can't be totaled: unknown,
    # not zero (see _per_100g for the only inferred values).
    missing_fields = set()
    counted = 0

    for ingredient in recipe.get("ingredients", []):
        check = check_ingredient(ingredient, index)
        label = ingredient.get("raw_text") or ingredient.get("name") or "<unknown ingredient>"
        if check.status == "not counted":
            continue
        if check.status == "excluded":
            excluded.append(label)
            continue
        counted += 1
        if check.status == "zero":
            continue  # plain water adds nothing, whatever the amount
        if check.status == "unknown" or check.food is None or check.grams is None:
            unmatched.append(label)
            continue

        scale = check.grams / 100.0
        for name in totals:
            per_100g = _per_100g(check.food, name)
            if per_100g is None:
                missing_fields.add(name)
            else:
                totals[name] += per_100g * scale

    if unmatched or counted == 0:
        return _record("unavailable", servings, None, excluded, unmatched)

    divisor = servings or 1  # no servings: the amounts are for the whole recipe
    per = {
        field: None if field in missing_fields else total / divisor
        for field, total in totals.items()
    }
    carbs, fiber, sugar_alcohols = (
        per["carbohydrates_g"],
        per["fiber_g"],
        per["sugar_alcohols_g"],
    )
    per["net_carbs_g"] = (
        None
        if carbs is None or fiber is None or sugar_alcohols is None
        else max(0.0, carbs - fiber - sugar_alcohols)
    )
    amounts = {field: _round_or_none(per[field]) for field in CALCULATED_FIELDS}
    return _record("calculated", servings, amounts, excluded, unmatched)
