"""
Nutrition calculation against the local USDA FoodData Central (FDC) dump.

Builds (and caches) a small lookup index of SR Legacy + Foundation Foods --
the generic, unbranded USDA reference foods, as opposed to Branded Food
products -- from the full FDC CSV export, then for each recipe:

  match each ingredient's normalized_name against that index (conservative
  exact-token-containment match, not similarity scoring -- see match_food())
  -> convert its parsed quantity/unit to grams (FDC per-food portion data
     where available, a rough volume fallback otherwise)
  -> scale that food's per-100g nutrients to the ingredient's grams
  -> sum across ingredients, divide by servings

Conservative by design, matching the rest of this pipeline: an ingredient
that can't be confidently matched, or has no parsed quantity/unit,
contributes nothing to the total and is reported in `unmatched_ingredients`
rather than silently guessed at.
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
}

# FDC measure_unit.csv ids for the volume units our ingredient parser
# produces (see ingredient_parsing.py's UNIT_MAP).
FDC_VOLUME_UNIT_IDS = {
    1000: "cup",
    1001: "tbsp",
    1002: "tsp",
}

# Units with an unambiguous gram equivalent -- no per-food data needed.
WEIGHT_UNIT_GRAMS = {
    "oz": 28.3495,
    "lb": 453.592,
}

# Last-resort volume -> gram fallback when a matched food has no FDC
# portion data for the needed unit. Assumes water-like density (1 g/mL),
# which is wrong for most ingredients (flour, honey, oil, ...) -- using
# this always drops the recipe's confidence to "low".
FALLBACK_ML_PER_UNIT = {
    "cup": 236.588,
    "tbsp": 14.7868,
    "tsp": 4.92892,
}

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
    """fdc_id -> {"cup": grams, "tbsp": grams, "tsp": grams}, from the
    per-food portion weights FDC recorded (e.g. "1 cup, packed" = N grams
    for that specific food). Only volume units we can parse are kept."""
    unit_names = {}
    with open(fdc_dir / "measure_unit.csv", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            unit_id = int(row["id"])
            if unit_id in FDC_VOLUME_UNIT_IDS:
                unit_names[unit_id] = FDC_VOLUME_UNIT_IDS[unit_id]

    portions = {}
    with open(fdc_dir / "food_portion.csv", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            fdc_id = row["fdc_id"]
            if fdc_id not in wanted_ids:
                continue
            try:
                unit_id = int(row["measure_unit_id"])
            except ValueError:
                continue
            unit_name = unit_names.get(unit_id)
            if unit_name is None:
                continue
            try:
                amount = float(row["amount"])
                gram_weight = float(row["gram_weight"])
            except (TypeError, ValueError):
                continue
            if amount <= 0:
                continue

            grams_per_unit = gram_weight / amount
            # A food can have more than one recorded portion for the same
            # unit (e.g. "1 cup, chopped" vs "1 cup, whole"); keep the
            # first one seen rather than averaging or guessing which
            # preparation the recipe means.
            portions.setdefault(fdc_id, {}).setdefault(unit_name, grams_per_unit)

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

    return {"foods": foods}


def load_or_build_index(fdc_dir, cache_path, force_rebuild=False):
    cache_path = Path(cache_path)

    if not force_rebuild and cache_path.exists():
        with open(cache_path, "r", encoding="utf-8") as f:
            index = json.load(f)
    else:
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


def convert_to_grams(quantity, unit, food_entry):
    """
    Convert a parsed ingredient quantity/unit to grams for the matched
    food. Returns (grams, used_fallback) or (None, False) if it can't be
    converted at all (missing quantity/unit, or an unhandled unit).
    """
    if quantity is None or unit is None:
        return None, False

    if unit in WEIGHT_UNIT_GRAMS:
        return quantity * WEIGHT_UNIT_GRAMS[unit], False

    if unit in FALLBACK_ML_PER_UNIT:
        per_unit_grams = food_entry["portions"].get(unit)
        if per_unit_grams is not None:
            return quantity * per_unit_grams, False
        # No per-food portion data for this food/unit pair -- fall back to
        # a generic water-density volume estimate. Marked as low
        # confidence by the caller.
        return quantity * FALLBACK_ML_PER_UNIT[unit], True

    return None, False


def calculate_recipe_nutrition(recipe, index):
    """
    Compute a recipe's per-serving nutrition_summary, or None if nothing
    in the recipe could be matched/converted at all.
    """
    ingredients = recipe.get("ingredients", [])
    if not ingredients:
        return None

    totals = {field: 0.0 for field in FDC_NUTRIENT_IDS.values()}
    matched_count = 0
    used_fallback = False
    unmatched = []

    for ingredient in ingredients:
        name = ingredient.get("normalized_name") or ingredient.get("name")
        if not name:
            unmatched.append(ingredient.get("raw_text", "<unknown ingredient>"))
            continue

        food_entry, _num_candidates = match_food(name, index)
        if food_entry is None:
            unmatched.append(ingredient.get("raw_text", name))
            continue

        grams, used_generic_fallback = convert_to_grams(
            ingredient.get("quantity"), ingredient.get("unit"), food_entry
        )
        if grams is None:
            unmatched.append(ingredient.get("raw_text", name))
            continue

        used_fallback = used_fallback or used_generic_fallback
        matched_count += 1
        scale = grams / 100.0
        for field, per_100g in food_entry["per_100g"].items():
            totals[field] += per_100g * scale

    if matched_count == 0:
        return None

    servings = recipe.get("servings") or 1
    servings_known = bool(recipe.get("servings"))
    per_serving = {field: round(total / servings, 2) for field, total in totals.items()}

    if servings_known and not used_fallback and not unmatched:
        confidence = "high"
    elif matched_count >= max(1, len(ingredients) - 1) and (servings_known or not unmatched):
        confidence = "medium"
    else:
        confidence = "low"

    return {
        "per_serving": per_serving,
        "method": "USDA FoodData Central (SR Legacy + Foundation) per-ingredient lookup",
        "confidence": confidence,
        "unmatched_ingredients": unmatched,
    }
