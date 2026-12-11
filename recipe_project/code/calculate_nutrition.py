"""
Nutrition calculation against the local USDA FoodData Central (FDC) dump.

Builds (and caches) a small lookup index of SR Legacy + Foundation Foods --
the generic, unbranded USDA reference foods, as opposed to Branded Food
products -- from the full FDC CSV export, then for each recipe:

  match each ingredient's normalized_name against that index (conservative
  exact-token-containment match, not similarity scoring -- see match_food())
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
import re
from pathlib import Path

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


def _per_100g(food_entry, field):
    """The food's amount of `field` per 100 g, or None when it isn't known."""
    value = food_entry["per_100g"].get(field)
    if value is not None:
        return value
    if field == "sugar_alcohols_g":
        return 0.0
    if field == "fiber_g" and food_entry["per_100g"].get("carbohydrates_g") == 0:
        return 0.0
    return None


# Bump when build_nutrition_index() output changes, so an old cache is rebuilt.
# 2: SR Legacy portions read from modifier text; count units; new nutrients.
INDEX_VERSION = 2

METHOD = "USDA FoodData Central (SR Legacy + Foundation) per-ingredient lookup"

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
COUNT_UNITS = {"large", "medium", "small", "clove", "slice", "stick", "stalk", "leaf", "head"}

# A whole item counted without a size ("2 carrots", "1 onion", "3 eggs") is
# that food's USDA "medium" portion, except where the usual recipe convention
# differs. Keyed by the first word of the matched food's USDA description.
# A food with no such portion stays unknown.
DEFAULT_COUNT_SIZE = "medium"
DEFAULT_COUNT_SIZE_BY_FOOD = {
    "egg": "large",  # recipes assume large eggs (USDA "Egg, whole, raw, fresh": 1 large = 50 g)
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


def portion_unit(text):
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


def _tokenize(text):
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
        if len(word) > 3 and word.endswith("s"):
            word = word[:-1]
        tokens.add(word)
    return tokens


# -------------------------
# Index building (slow, one-time; result is cached to disk)
# -------------------------


def _wanted_fdc_ids(fdc_dir):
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


def _descriptions(fdc_dir, wanted_ids):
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


def _portions(fdc_dir, wanted_ids):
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
            except (TypeError, ValueError):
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


def _nutrients_per_100g(fdc_dir, wanted_ids):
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
            except (TypeError, ValueError):
                continue
            nutrients.setdefault(fdc_id, {})[field] = amount
    return nutrients


def build_nutrition_index(fdc_dir):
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


def load_or_build_index(fdc_dir, cache_path, force_rebuild=False):
    cache_path = Path(cache_path)

    index = None
    if not force_rebuild and cache_path.exists():
        with open(cache_path, encoding="utf-8") as f:
            index = json.load(f)
        if index.get("version") != INDEX_VERSION:
            index = None  # built by older code (fewer nutrients or portions): rebuild
    if index is None:
        index = build_nutrition_index(fdc_dir)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(index, f)

    # Token sets are cheap to recompute (a few thousand short strings) and
    # aren't worth persisting in the cache file, so they're added in
    # memory every load rather than baked into build_nutrition_index().
    for food in index["foods"]:
        food["_tokens"] = _tokenize(food["description"])

    return index


# -------------------------
# Per-recipe calculation
# -------------------------


def match_food(normalized_name, index):
    """
    Conservative match of an ingredient's normalized_name against the FDC
    index: a candidate only qualifies if *every* word of the ingredient
    name appears somewhere in the candidate's description (exact token
    containment, not similarity scoring -- a plain similarity score like
    rapidfuzz's WRatio turned out to rank things like "Candies,
    honey-combed, with peanut butter" above plain "Peanut butter, smooth
    style, without salt" for the query "peanut butter", which is exactly
    the kind of silent-wrong-guess this pipeline is meant to avoid).

    Among qualifying candidates, a plain-ingredient food_category (see
    COMPOSITE_CATEGORY_IDS) wins over a composite/prepared-dish category
    regardless of token count, and within the same category tier the
    fewest-tokens candidate wins -- USDA descriptions are "Food,
    qualifier, qualifier, ...", so fewer tokens generally means
    fewer/plainer qualifiers (e.g. "Peanut butter, creamy" over "Peanut
    butter, chunk style, without salt").

    Returns (food_entry, num_candidates) or (None, num_candidates) if no
    candidate contained every word of the ingredient name.
    """
    query_tokens = _tokenize(normalized_name)
    if not query_tokens:
        return None, 0

    candidates = [food for food in index["foods"] if query_tokens <= food["_tokens"]]
    if not candidates:
        return None, 0

    def sort_key(food):
        is_composite = food["category_id"] in COMPOSITE_CATEGORY_IDS
        return (is_composite, len(food["_tokens"]), food["description"])

    best = min(candidates, key=sort_key)
    return best, len(candidates)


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


def is_plain_water(name):
    """'water', 'warm water', 'water (approximately)' -- not 'coconut water'."""
    tokens = _tokenize(name or "")
    return "water" in tokens and tokens <= _PLAIN_WATER_WORDS


def _default_count_size(food_entry):
    first_word = re.match(r"[a-z]+", food_entry["description"].lower())
    key = first_word.group(0) if first_word else ""
    return DEFAULT_COUNT_SIZE_BY_FOOD.get(key, DEFAULT_COUNT_SIZE)


def convert_to_grams(quantity, unit, food_entry):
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


def _round_or_none(value):
    return None if value is None else round(value, 2)


def _record(status, servings, amounts, excluded, unmatched):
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


def calculate_recipe_nutrition(recipe, index):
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
        kind = ingredient.get("kind")
        if kind in NOT_COUNTED_KINDS:
            continue
        label = ingredient.get("raw_text") or ingredient.get("name") or "<unknown ingredient>"
        if kind in EXCLUDED_KINDS:
            excluded.append(label)
            continue

        counted += 1
        name = ingredient.get("normalized_name") or ingredient.get("name")
        if is_plain_water(name):
            continue  # adds nothing, whatever the amount
        food_entry = match_food(name, index)[0] if name else None
        if food_entry is None:
            unmatched.append(label)
            continue
        grams = convert_to_grams(ingredient.get("quantity"), ingredient.get("unit"), food_entry)
        if grams is None:
            unmatched.append(label)
            continue

        scale = grams / 100.0
        for field in totals:
            per_100g = _per_100g(food_entry, field)
            if per_100g is None:
                missing_fields.add(field)
            else:
                totals[field] += per_100g * scale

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
