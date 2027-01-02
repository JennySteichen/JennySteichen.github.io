"""
Deterministic, ingredient-keyword-based dietary tag inference.

Tags are heuristics based on known ingredient keyword lists, not a
verified guarantee. Matching is intentionally conservative: a tag is
only added when no disqualifying keyword is found among the recipe's
ingredients. This can under-tag (missing a tag) but will not over-tag
(wrongly claiming a tag) -- missing a tag is the safe failure mode.

Do not rely on these tags alone for medical allergy decisions.
"""

from collections.abc import Iterable
from typing import Any

KETO_TAG = "keto"
MAX_KETO_NET_CARBS_G = 5.0  # per serving; the family's own limit

MEAT_FISH_POULTRY_KEYWORDS = {
    "chicken",
    "beef",
    "pork",
    "bacon",
    "sausage",
    "ham",
    "turkey",
    "lamb",
    "veal",
    "duck",
    "goat",
    "venison",
    "fish",
    "salmon",
    "tuna",
    "shrimp",
    "prawn",
    "crab",
    "lobster",
    "clam",
    "mussel",
    "oyster",
    "scallop",
    "anchovy",
    "squid",
    "octopus",
    "gelatin",
    "lard",
    "chicken broth",
    "beef broth",
    "fish sauce",
}

DAIRY_KEYWORDS = {
    "milk",
    "cheese",
    "butter",
    "cream",
    "yogurt",
    "yoghurt",
    "ghee",
    "whey",
    "casein",
    "buttermilk",
    "custard",
    "sour cream",
    "condensed milk",
    "evaporated milk",
    "ice cream",
}

# Ingredients that would otherwise false-match a DAIRY_KEYWORDS substring
# (e.g. "butter" inside "peanut butter", "milk" inside "oat milk") but
# contain no dairy. Stripped out of ingredient text before dairy matching
# runs.
NON_DAIRY_DAIRY_LOOKALIKES = {
    "peanut butter",
    "almond butter",
    "cashew butter",
    "sunflower butter",
    "sunflower seed butter",
    "cocoa butter",
    "shea butter",
    "apple butter",
    "coconut butter",
    "soy nut butter",
    "hazelnut butter",
    "pumpkin seed butter",
    "oat milk",
    "almond milk",
    "coconut milk",
    "soy milk",
    "cashew milk",
    "rice milk",
    "hemp milk",
    "pea milk",
    "macadamia milk",
    "coconut cream",
    "oat cream",
    "cashew cream",
    "soy cream",
    "coconut yogurt",
    "coconut yoghurt",
    "soy yogurt",
    "soy yoghurt",
    "almond yogurt",
    "almond yoghurt",
    "cashew yogurt",
    "cashew yoghurt",
    "oat yogurt",
    "oat yoghurt",
}

GLUTEN_KEYWORDS = {
    "wheat",
    "flour",
    "barley",
    "rye",
    "malt",
    "farro",
    "spelt",
    "semolina",
    "couscous",
    "bulgur",
    "seitan",
    "breadcrumb",
    "bread crumb",
    "pasta",
    "noodle",
    "soy sauce",
    "beer",
}


def _ingredient_texts(recipe: dict) -> list[str]:
    texts = []
    for ingredient in recipe.get("ingredients", []):
        for field in ("normalized_name", "name", "raw_text"):
            value = ingredient.get(field)
            if value:
                texts.append(value.lower())
    return texts


def _contains_any(
    texts: list[str], keywords: Iterable[str], exceptions: Iterable[str] = ()
) -> bool:
    for text in texts:
        for exception in exceptions:
            text = text.replace(exception, "")
        if any(keyword in text for keyword in keywords):
            return True
    return False


def infer_dietary_tags(recipe: dict) -> list[str]:
    """
    Return a list of dietary tags inferred from ingredient keyword
    matches. Returns an empty list if the recipe has no parsed
    ingredients to check.
    """
    texts = _ingredient_texts(recipe)
    if not texts:
        return []

    tags = []

    if not _contains_any(texts, MEAT_FISH_POULTRY_KEYWORDS):
        tags.append("vegetarian")

    if not _contains_any(texts, DAIRY_KEYWORDS, exceptions=NON_DAIRY_DAIRY_LOOKALIKES):
        tags.append("dairy-free")

    if not _contains_any(texts, GLUTEN_KEYWORDS):
        tags.append("gluten-free")

    return tags


def is_keto(recipe: dict[str, Any]) -> bool:
    """True when the recipe is known to have at most MAX_KETO_NET_CARBS_G net carbs a serving.

    False when that can't be told: the net carbs are missing, or it isn't said for how much
    they are. Amounts for a whole recipe are divided by its servings; without servings, only a
    whole recipe within the limit counts.
    """
    nutrition = recipe.get("nutrition") or {}
    net_carbs = (nutrition.get("amounts") or {}).get("net_carbs_g")
    basis = nutrition.get("basis")
    if net_carbs is None or basis is None:
        return False
    if basis == "recipe":
        net_carbs /= max(1, recipe.get("servings") or nutrition.get("servings") or 1)
    return net_carbs <= MAX_KETO_NET_CARBS_G


def shown_tags(recipe: dict[str, Any]) -> list[str]:
    """The recipe's tags, with "keto" added when its net carbs allow and nobody typed it.

    Worked out each time instead of saved with the recipe, so it follows the nutrition when
    that changes.
    """
    tags = list(recipe.get("tags") or [])
    if is_keto(recipe) and KETO_TAG not in (tag.casefold() for tag in tags):
        tags.append(KETO_TAG)
    return tags
