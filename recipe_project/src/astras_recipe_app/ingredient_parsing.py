"""
Ingredient line parsing: "1 1/2 cups rolled oats, chopped" -> quantity 1.5,
unit "cup", name "rolled oats, chopped", normalized name, notes.

Also tells apart the lines in an ingredient list that aren't ingredients:
list headings ("Spices", "DOSA PANCAKE:"), kept with kind "heading", and
debris (attribution and copyright lines, unreadable PDF text), which the
caller drops.
"""

import html
import re
from typing import Any

UNICODE_FRACTIONS = {
    "½": 0.5,
    "¼": 0.25,
    "¾": 0.75,
    "⅓": 1 / 3,
    "⅔": 2 / 3,
    "⅛": 0.125,
    "⅜": 0.375,
    "⅝": 0.625,
    "⅞": 0.875,
}
_FRACTION_CHARS = "".join(UNICODE_FRACTIONS)

# Unit spellings (lowercase, trailing "." removed) -> canonical unit. Size
# words are units too: "1 large egg" is one large-egg portion, which USDA
# gives a weight for.
UNIT_MAP = {
    **dict.fromkeys(["c", "cup", "cups"], "cup"),
    **dict.fromkeys(["tbsp", "tbsps", "tbs", "tbl", "tablespoon", "tablespoons"], "tbsp"),
    **dict.fromkeys(["tsp", "tsps", "teaspoon", "teaspoons"], "tsp"),
    **dict.fromkeys(["lb", "lbs", "pound", "pounds"], "lb"),
    **dict.fromkeys(["oz", "ounce", "ounces"], "oz"),
    **dict.fromkeys(["fl oz", "fl. oz", "fluid ounce", "fluid ounces"], "fl oz"),
    **dict.fromkeys(["g", "gm", "gram", "grams"], "g"),
    **dict.fromkeys(["kg", "kilogram", "kilograms"], "kg"),
    **dict.fromkeys(["ml", "milliliter", "milliliters", "millilitre", "millilitres"], "ml"),
    **dict.fromkeys(["l", "liter", "liters", "litre", "litres"], "l"),
    **dict.fromkeys(["qt", "quart", "quarts"], "quart"),
    **dict.fromkeys(["pt", "pint", "pints"], "pint"),
    **dict.fromkeys(["pinch", "pinches"], "pinch"),
    **dict.fromkeys(["dash", "dashes"], "dash"),
    **dict.fromkeys(["bunch", "bunches"], "bunch"),
    **dict.fromkeys(["can", "cans"], "can"),
    **dict.fromkeys(["jar", "jars"], "jar"),
    **dict.fromkeys(["package", "packages", "pkg", "pkgs"], "package"),
    **dict.fromkeys(["stick", "sticks"], "stick"),
    **dict.fromkeys(["clove", "cloves"], "clove"),
    **dict.fromkeys(["inch", "inches"], "inch"),
    **dict.fromkeys(["stalk", "stalks", "rib", "ribs"], "stalk"),  # "2 ribs celery"
    **dict.fromkeys(["block", "blocks"], "block"),  # "2 blocks extra-firm tofu"
    **dict.fromkeys(["small"], "small"),
    **dict.fromkeys(["medium", "med"], "medium"),
    **dict.fromkeys(["large", "lg"], "large"),
}

# Case matters only for the one-letter cookbook abbreviations: "1 T sugar" is
# a tablespoon, "1 t salt" a teaspoon.
_CASE_SENSITIVE_UNITS = {"T": "tbsp", "t": "tsp"}

# One amount: "1 1/2", "1-1/2", "1 ½", "1½", "1/2", "½", "1.5", ".5", "2".
_NUMBER = (
    rf"(?:\d+\s+\d+/\d+|\d+-\d+/\d+|\d+\s*[{_FRACTION_CHARS}]|\d+/\d+"
    rf"|[{_FRACTION_CHARS}]|\d*\.\d+|\d+)"
)
# An amount at the start of the line, optionally a range ("1-2", "3½–4", "2 to 3").
_AMOUNT_RE = re.compile(
    rf"^(?P<low>{_NUMBER})(?:\s*(?:-|–|—|to\s)\s*(?P<high>{_NUMBER}))?(?![\d/])"
)


def parse_quantity(token: str) -> float | None:
    """The number an amount stands for ("1 1/2" -> 1.5, "1-1/2" -> 1.5, "½" -> 0.5),
    or None when it isn't one."""
    token = token.strip()
    mixed = re.fullmatch(r"(\d+)(?:\s+|-)(\d+)/(\d+)", token)
    if mixed:
        whole, num, denom = (int(g) for g in mixed.groups())
        return whole + num / denom if denom else None
    unicode_mixed = re.fullmatch(rf"(\d*)\s*([{_FRACTION_CHARS}])", token)
    if unicode_mixed:
        whole = float(unicode_mixed.group(1) or 0)
        return whole + UNICODE_FRACTIONS[unicode_mixed.group(2)]
    fraction = re.fullmatch(r"(\d+)/(\d+)", token)
    if fraction:
        num, denom = (int(g) for g in fraction.groups())
        return num / denom if denom else None
    if re.fullmatch(r"\d*\.\d+|\d+", token):
        return float(token)
    return None


def _split_unit(rest: str) -> tuple[str | None, str]:
    """(unit, text after it) from the text after the amount, or (None, rest)."""
    rest = rest.lstrip(" -")  # "1-inch ginger"
    two_words = re.match(r"(\S+\s+\S+?)\.?(?=\s|$)", rest)
    if two_words and two_words.group(1).lower() in UNIT_MAP:  # "fl oz"
        return UNIT_MAP[two_words.group(1).lower()], rest[two_words.end() :]
    one_word = re.match(r"([A-Za-z]+)\.?(?=[\s,(]|$)", rest)
    if not one_word:
        return None, rest
    token = one_word.group(1)
    unit = _CASE_SENSITIVE_UNITS.get(token) or UNIT_MAP.get(token.lower())
    if unit is None:
        return None, rest
    return unit, rest[one_word.end() :]


_SIZE_UNITS = {"small", "medium", "large"}
# "5 small cloves garlic": the clove is the unit, the size a note.
_SIZED_CLOVE_RE = re.compile(r"^\s*cloves?\b\.?", re.IGNORECASE)
# "2 garlic cloves, minced": the clove comes after the food. Only garlic, so
# "5 whole cloves" (the spice) stays a name.
_GARLIC_CLOVE_RE = re.compile(r"^(?P<food>(?:\w+\s+)?garlic)\s+cloves?\b", re.IGNORECASE)


def _clove_unit(unit: str | None, rest: str) -> tuple[str | None, str, str | None]:
    """(unit, rest, size note) with garlic cloves read as the clove unit."""
    if unit in _SIZE_UNITS:
        clove = _SIZED_CLOVE_RE.match(rest)
        if clove:
            return "clove", rest[clove.end() :], unit
    if unit is None:
        garlic = _GARLIC_CLOVE_RE.match(rest.strip())
        if garlic:
            return "clove", garlic.group("food") + rest.strip()[garlic.end() :], None
    return unit, rest, None


# Amounts left to the cook: never counted toward nutrition, listed in its
# footnote instead ("Not included: salt to taste").
_TO_TASTE_RE = re.compile(
    r"\b(?:to\s+taste|as\s+needed|as\s+desired|if\s+desired|optional(?:ly)?"
    r"|(?:for|to)\s+garnish|for\s+serving|pinch(?:es)?|dash(?:es)?)\b",
    re.IGNORECASE,
)
_TO_TASTE_UNITS = {"pinch", "dash"}
# Seasonings named with no amount ("Salt", "Black pepper") are added to taste.
_BARE_SEASONINGS = {
    "salt",
    "sea salt",
    "kosher salt",
    "pepper",
    "black pepper",
    "ground black pepper",
    "freshly ground black pepper",
    "salt and pepper",
    "salt & pepper",
    "salt and black pepper",
    "salt & black pepper",
}


# A second amount with a unit after the first ("1 ½ cups flax seeds 1/3 cup
# sunflower seeds optional"): two ingredients run together, as a two-column
# layout copies. Amounts in parentheses ("1 can (15 oz)") don't count.
_INNER_AMOUNT_RE = re.compile(rf"(?<![\w/.]){_NUMBER}\s*([A-Za-z]+)\.?(?![A-Za-z])")


# Words that tie a following amount to the ingredient before it ("1/2 cup plus
# 4 Tbsp flour", "fresh mint or 1/8 cup dried", "about 4 cups sliced"), so it
# doesn't start a new one.
_JOINING_WORDS = {
    "or",
    "plus",
    "and",
    "about",
    "approximately",
    "approx",
    "to",
    "make",
    "into",
    "in",
    "of",
    "than",
    "with",
    "per",
    "each",
    "a",
    "an",
    "the",
    "equivalent",
    "total",
    "using",
}
# Units that measure a piece, not an amount of a new ingredient ("cut into 1/2 inch cubes").
_NOT_A_NEW_INGREDIENT_UNITS = {"inch"}

# The size the pieces are cut to, which isn't part of the food's name:
# "cut into 1-inch cubes", "sliced ½-inch thick", "diced in 1/2 inch pieces".
_PIECE_SIZE_RE = re.compile(
    r"[,\s-]*(?:\b(?:cut|diced|sliced|chopped)\s+)?(?:\bin(?:to)?\s+)?"
    r"[\d½¼¾⅓⅔⅛][\d½¼¾⅓⅔⅛/.–\s-]*inch(?:es)?\b"
    r"(?:\s+(?:thick|thin|wide|long|pieces?|cubes?|chunks?|slices?|rounds?|strips?)\b)?"
)


def _starts_new_ingredient(before: str) -> bool:
    """Whether an amount after `before` (the line so far) begins a new ingredient."""
    head = before.rstrip()
    # After a joining mark, or after a bare count ("OR 1 16oz can": a package size).
    if not head or head[-1] in "+/~-–—=(:" or re.search(rf"(?:\d|[{_FRACTION_CHARS}])$", head):
        return False
    last_word = re.findall(r"[A-Za-z]+", head[-20:])
    if last_word and head.endswith(last_word[-1]) and last_word[-1].lower() in _JOINING_WORDS:
        return False
    # Some of the food's name must come first: "1 pkg 14 oz paneer" and "1 15oz can"
    # are one ingredient with its package size.
    name = parse_ingredient_line(head)["name"]
    return bool(re.search(r"[a-z]", name))


def split_ingredient_line(line: str) -> list[str]:
    """
    The ingredients on one line. A two-column layout copied as text runs two
    ingredients together ("1 ½ cups flax seeds 1/3 cup sunflower seeds
    optional"); each amount and unit that starts a new ingredient begins a new
    line: ["1 ½ cups flax seeds", "1/3 cup sunflower seeds optional"]. Only
    lines that start with an amount are split; a line of nutrition numbers is not.
    """
    text = _clean(line)
    if not _AMOUNT_RE.match(text) or re.search(r"calorie|kcal", text, re.IGNORECASE):
        return [line]
    depth = 0
    starts = [0]
    for match in _INNER_AMOUNT_RE.finditer(text):
        # Skip amounts in parentheses: "4 cup loki squash (about 1/2 lb) 1 tsp ginger".
        depth = text[: match.start()].count("(") - text[: match.start()].count(")")
        if depth > 0 or match.start() == 0:
            continue
        token = match.group(1)
        unit = _CASE_SENSITIVE_UNITS.get(token) or UNIT_MAP.get(token.lower())
        if unit is None or unit in _NOT_A_NEW_INGREDIENT_UNITS:
            continue
        if _starts_new_ingredient(text[starts[-1] : match.start()]):
            starts.append(match.start())
    if len(starts) == 1:
        return [line]
    ends = [*starts[1:], len(text)]
    return [text[a:b].strip(" ,;") for a, b in zip(starts, ends, strict=True)]


def has_second_amount(rest: str, leading_amount: bool = True) -> bool:
    """True when the text after the first amount holds another amount and unit.
    Without a leading amount ("Optional: 1 tsp vanilla") the first one found
    inside is the line's own, so it takes two."""
    outside = re.sub(r"\([^)]*\)", " ", rest)
    needed = 1 if leading_amount else 2
    for match in _INNER_AMOUNT_RE.finditer(outside):
        token = match.group(1)
        # "1/4 cup fresh mint or 1/8 cup dried mint": one ingredient, two choices.
        alternative = re.search(r"\bor\s*$", outside[: match.start()], re.IGNORECASE)
        unit = _CASE_SENSITIVE_UNITS.get(token) or UNIT_MAP.get(token.lower())
        # "a cucumber, 8 inches long" gives a size, not a second ingredient.
        if not alternative and unit and unit not in _NOT_A_NEW_INGREDIENT_UNITS:
            needed -= 1
            if needed == 0:
                return True
    return False


def _is_to_taste(text: str, quantity: float | None, unit: str | None, name: str) -> bool:
    if unit in _TO_TASTE_UNITS or _TO_TASTE_RE.search(text):
        return True
    return quantity is None and name.strip(" .,;") in _BARE_SEASONINGS


def _clean(line: str) -> str:
    """Undo HTML escapes ("&amp;") and invisible characters a copied line can start with."""
    line = html.unescape(line).replace("⠀", " ").replace(" ", " ").replace("⁄", "/")
    return " ".join(line.split())


_RANGE_NOTE_RE = re.compile(r"(?:^|,\s*)range: [^,]*")


def amount_range(ingredient: dict[str, Any]) -> tuple[float | None, float | None]:
    """The ingredient's amount as (lowest, highest): (2, 4) for "2-4 Tbsp", (2, None) for "2 Tbsp".

    The highest is read from the line as written, so recipes stored before it was used work too.
    """
    low, raw = ingredient.get("quantity"), ingredient.get("raw_text")
    if not isinstance(low, (int, float)) or isinstance(low, bool):
        return None, None
    amount = _AMOUNT_RE.match(_clean(raw)) if isinstance(raw, str) else None
    if amount is None or amount.group("high") is None:
        return low, None
    high = parse_quantity(amount.group("high"))
    if parse_quantity(amount.group("low")) != low or high is None or high <= low:
        return low, None
    return low, high


def middle_amount(ingredient: dict[str, Any]) -> float | None:
    """The amount to count for nutrition: the middle of a range ("2-4 Tbsp" counts as 3)."""
    low, high = amount_range(ingredient)
    return low if low is None or high is None else (low + high) / 2


def without_range_note(notes: str | None) -> str | None:
    """The notes without the "range: 2-4" that parse_ingredient_line adds."""
    if not notes:
        return notes
    return _RANGE_NOTE_RE.sub("", notes).strip(" ,") or None


def parse_ingredient_line(line: str) -> dict[str, Any]:
    """
    Parse an ingredient line into quantity, unit, name, notes. A range
    ("1-2 hot green chillies") is stored as its lower number, with the range in
    notes; `amount_range` gives both ends and `middle_amount` the amount to count.
    """
    original = line
    text = _clean(line)
    quantity = None
    unit = None
    extra_notes = []

    if "�" in text:
        extra_notes.append("encoding error in quantity")

    amount = _AMOUNT_RE.match(text)
    rest = text
    if amount:
        quantity = parse_quantity(amount.group("low"))
        if amount.group("high") is not None:
            extra_notes.append(f"range: {amount.group(0).strip()}")
        rest = text[amount.end() :]
        # A unit glued to the amount: "1/2c water", "200g tofu".
        unit, rest = _split_unit(rest)
        unit, rest, size = _clove_unit(unit, rest)
        if size:
            extra_notes.append(size)

    name = rest.strip().lower()
    name = re.sub(r"^of\s+", "", name)  # "1/2 cup of sugar"
    food_name = name
    piece_size = _PIECE_SIZE_RE.search(name)
    if piece_size:  # "tempeh, sliced ½-inch thick" is tempeh
        food_name = (name[: piece_size.start()] + name[piece_size.end() :]).strip(" ,-")
        extra_notes.append(piece_size.group(0).strip(" ,-"))
    normalized_name, notes = normalize_ingredient_name(food_name)
    if extra_notes:
        notes = ", ".join([*extra_notes, *([notes] if notes else [])])

    result = {
        "raw_text": original,
        "name": name,
        "normalized_name": normalized_name,
        "quantity": quantity,
        "unit": unit,
        "notes": notes,
    }
    if has_second_amount(rest, leading_amount=amount is not None):
        # Two ingredients on one line: neither may be dropped as "optional", so
        # the line counts and, being no single food, stays unknown.
        result["notes"] = ", ".join(filter(None, ["two ingredients on one line", notes]))
    elif _is_to_taste(text, quantity, unit, name):
        result["kind"] = "to_taste"
    return result


# -------------------------
# Lines in an ingredient list that aren't ingredients
# -------------------------

# One-word or short labels that head part of an ingredient list.
_HEADING_WORDS = {
    "batter",
    "crust",
    "dough",
    "dressing",
    "filling",
    "for serving",
    "for the dressing",
    "for the sauce",
    "frosting",
    "garnish",
    "glaze",
    "marinade",
    "optional",
    "sauce",
    "spices",
    "to serve",
    "topping",
    "toppings",
    "vegetables",
}

# "Adapted from Cooking Light", "Based on recipe at http://...", "* You found
# this recipe on ...", "Recipe by ...", "Copyright 2006", "Elizabeth MacDowell,
# N.C.| http://www.meatfreeketo.com | liz@meatfreeketo.com".
_ATTRIBUTION_RE = re.compile(
    r"^[\W_]*(?:adapted\s+from|based\s+on\s+(?:a\s+)?recipe|you\s+found\s+this\s+recipe"
    r"|recipe\s+(?:by|from|courtesy)|courtesy\s+of|copyright|©)",
    re.IGNORECASE,
)
_WEB_OR_EMAIL_RE = re.compile(r"https?://|www\.|\b[\w.+-]+@[\w-]+\.[a-z]{2,}\b", re.IGNORECASE)


def is_ingredient_heading(line: str) -> bool:
    """'Spices', 'Optional:', 'DOSA PANCAKE:' -- a label within the list, not an ingredient."""
    text = _clean(line)
    if not text or _AMOUNT_RE.match(text):
        return False
    label = text.rstrip(":").strip().casefold()
    if label in _HEADING_WORDS:
        return True
    return text.endswith(":") and len(text.split()) <= 6


def parse_ingredient_heading(line: str) -> dict[str, Any]:
    """An ingredient-list heading as an ingredient entry of kind "heading"."""
    label = _clean(line).rstrip(":").strip()
    return {
        "raw_text": line,
        "name": label,
        "normalized_name": label.lower(),
        "quantity": None,
        "unit": None,
        "notes": None,
        "kind": "heading",
    }


def is_ingredient_debris(line: str) -> bool:
    """
    A line that is neither an ingredient nor a heading: an attribution or
    copyright line, a web or email credit, unreadable PDF text
    ("M(cid:603)(cid:565)..."), or a line with no letters at all.
    """
    text = _clean(line)
    if "(cid:" in text or not re.search(r"[A-Za-z]", text):
        return True
    if _ATTRIBUTION_RE.match(text):
        return True
    return bool(_WEB_OR_EMAIL_RE.search(text)) and not _AMOUNT_RE.match(text)


"""
Ingredient Normalization

"raw_text": "7 cups puffed amaranth",
"name": "puffed amaranth",
"normalized_name": "amaranth, puffed",
"""
INGREDIENT_SYNONYMS = {
    # onions
    "green onion": "scallion",
    "green onions": "scallion",
    "spring onion": "scallion",
    "spring onions": "scallion",
    # apples
    "apples": "apple",
    "dehydrated apples": "dried apple",
    "dried apples": "dried apple",
    # fats
    "olive oils": "olive oil",
    # grains
    "puffed amaranth": "amaranth, puffed",
}


# Purely mechanical prep words: they never change which food an ingredient
# is, so they're always safe to strip into `notes` before synonym lookup.
COSMETIC_PREP_WORDS = {
    "chopped",
    "minced",
    "diced",
    "sliced",
    "melted",
    "softened",
    "peeled",
    "finely",
    "roughly",
    "coarsely",
    "thinly",
    "divided",
}

# Identity-changing prep words: "dried"/"dehydrated" apples are a
# meaningfully different food (and different nutrition) from fresh apples,
# so these must stay eligible to match a synonym key like "dried apples"
# before being stripped.
IDENTITY_PREP_WORDS = {"dehydrated", "dried", "fresh", "ground"}

PREPARATION_WORDS = COSMETIC_PREP_WORDS | IDENTITY_PREP_WORDS


def singularize(word: str) -> str:
    """A word in its singular form, by simple suffix rules (`tomatoes` -> `tomato`)."""
    if word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith("oes"):  # potatoes, tomatoes
        return word[:-2]
    if word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def normalize_ingredient_name(name: str) -> tuple[str, str | None]:
    """
    Normalize ingredient names conservatively.
    Returns (normalized_name, notes)
    """
    tokens = name.lower().split()

    def bare(token: str) -> str:  # "minced," is still "minced"
        return token.rstrip(",;:.")

    cosmetic_stripped = [t for t in tokens if bare(t) not in COSMETIC_PREP_WORDS]
    core_tokens = [t for t in cosmetic_stripped if bare(t) not in IDENTITY_PREP_WORDS]

    # Try synonym matches from least- to most-aggressively stripped, so an
    # identity-changing word like "dried" stays available to match a key
    # like "dried apples" even when a cosmetic word ("chopped") preceded it.
    for candidate_tokens in (cosmetic_stripped, core_tokens):
        candidate = " ".join(candidate_tokens)
        if candidate in INGREDIENT_SYNONYMS:
            normalized = INGREDIENT_SYNONYMS[candidate]
            notes = [t for t in tokens if t not in candidate_tokens]
            notes_text = ", ".join(notes) if notes else None
            return normalized, notes_text

    # No synonym match at any stage: fall back to plain singularization,
    # with all prep words (cosmetic and identity) moved to notes.
    normalized = " ".join(singularize(t) for t in core_tokens).strip(" ,;:")
    notes = [bare(t) for t in tokens if t not in core_tokens]
    notes_text = ", ".join(notes) if notes else None
    return normalized, notes_text
