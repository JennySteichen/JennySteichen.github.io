import re

UNICODE_FRACTIONS = {
    "½": 0.5,
    "¼": 0.25,
    "¾": 0.75,
    "⅓": 1/3,
    "⅔": 2/3,
    "⅛": 0.125,
    "⅜": 0.375,
    "⅝": 0.625,
    "⅞": 0.875,
}

UNIT_MAP = {
    "cup": "cup",
    "cups": "cup",
    "tbsp": "tbsp",
    "tablespoon": "tbsp",
    "tablespoons": "tbsp",
    "tsp": "tsp",
    "teaspoon": "tsp",
    "teaspoons": "tsp",
    "lb": "lb",
    "lbs": "lb",
    "pound": "lb",
    "pounds": "lb",
    "oz": "oz",
    "ounce": "oz",
    "ounces": "oz",
}


def normalize_unit_token(token: str) -> str:
    """
    Normalize a unit token for lookup.
    """
    token = token.lower().strip()

    # Handle simple plurals
    if token.endswith("s"):
        token = token[:-1]

    return token


def parse_quantity(token: str):
    token = token.strip()

    # Exact unicode fraction
    if token in UNICODE_FRACTIONS:
        return UNICODE_FRACTIONS[token]

    # Mixed unicode fraction (e.g. 1½)
    for frac, val in UNICODE_FRACTIONS.items():
        if token.endswith(frac):
            try:
                whole = float(token[:-1])
                return whole + val
            except ValueError:
                pass

    # Simple integer
    if re.fullmatch(r"\d+", token):
        return float(token)

    # Simple fraction 1/2
    if re.fullmatch(r"\d+/\d+", token):
        num, denom = token.split("/")
        return float(num) / float(denom)

    return None


def parse_ingredient_line(line: str):
    """
    Parse an ingredient line into quantity, unit, name, notes.
    """
    original = line
    tokens = line.lower().split()
    quantity = None
    unit = None
    remaining = tokens[:]

    if "\uFFFD" in line:
        notes = "encoding error in quantity"

    # Try quantity in first token
    if remaining:
        q = parse_quantity(remaining[0])
        if q is not None:
            quantity = q
            remaining = remaining[1:]

    # Try unit in next token
    if remaining:
        unit_token = normalize_unit_token(remaining[0])
        if unit_token in UNIT_MAP:
            unit = UNIT_MAP[unit_token]
            remaining = remaining[1:]

    name = " ".join(remaining).strip()
    normalized_name, notes = normalize_ingredient_name(name)

    return {
        "raw_text": original,
        "name": name,
        "normalized_name": normalized_name,
        "quantity": quantity,
        "unit": unit,
        "notes": notes,
    }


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


PREPARATION_WORDS = {
    "chopped", "minced", "diced", "sliced",
    "dehydrated", "dried", "fresh", "ground"
}


def singularize(word: str) -> str:
    if word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word

def normalize_ingredient_name(name: str):
    """
    Normalize ingredient names conservatively.
    Returns (normalized_name, notes)
    """
    tokens = name.lower().split()

    notes = []
    core_tokens = []

    for t in tokens:
        if t in PREPARATION_WORDS:
            notes.append(t)
        else:
            core_tokens.append(t)

    core = " ".join(core_tokens)

    # Exact synonym match first (most reliable)
    if core in INGREDIENT_SYNONYMS:
        normalized = INGREDIENT_SYNONYMS[core]
    else:
        # Singularize each token
        normalized = " ".join(singularize(t) for t in core_tokens)

    notes_text = ", ".join(notes) if notes else None
    return normalized, notes_text
