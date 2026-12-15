"""
Nutrition a recipe states itself ("Per serving: 268 Calories; 9g Total Fat; ...").

When the source gives its own nutrition, it is trusted as given and used
instead of a calculated estimate. Parsing is deliberately strict -- a
number is only taken when it sits right next to a nutrient name:

  "Calories: 390, Fat: 6 g"          label then number
  "313 calories | 1.2g net carbs"    number then label
  "CALORIES: 76TOTAL FAT: 6g"        glued PDF text

Ranges ("Net carbs: ~10-12 g") and percentages ("Fat: 68%") are not read as
amounts; they stay visible in `stated_text`. A recipe whose text holds two
different nutrition sets (a file with several recipes run together, or a
two-column PDF page) gets none: there's no telling which set is its own.

Net carbs (carbohydrates - fiber - sugar alcohols) are worked out when the
recipe doesn't state them, but only when that is safe: see derive_net_carbs().
"""

import re
from typing import Any

# Schema field for each nutrient name, most specific first: "net carbs" must
# win over "carbs", "saturated fat" over "fat", "sugar alcohols" over "sugar".
# Sugar and cholesterol are recognized (so their numbers are never misread as
# something else) but not kept: they aren't among the NUTRIENT_FIELDS shown.
_NUTRIENT_NAMES = [
    (r"net\s+carb(?:ohydrate)?s?", "net_carbs_g"),
    (r"(?:total\s+)?carb(?:ohydrate)?s?", "carbohydrates_g"),
    (r"(?:dietary\s+)?fib(?:er|re)", "fiber_g"),
    (r"sugar\s+alcohols?", "sugar_alcohols_g"),
    (r"(?:total\s+)?sugars?", "sugar_g"),
    (r"protein", "protein_g"),
    (r"sat(?:urated)?\.?\s+fat", "saturated_fat_g"),
    (r"(?:total\s+)?fat", "fat_g"),
    (r"sodium", "sodium_mg"),
    (r"cholesterol", "cholesterol_mg"),
    (r"calories|kcal|cals?\b", "calories_kcal"),
]

# The nutrients a stated or calculated nutrition record carries, in display order.
NUTRIENT_FIELDS = (
    "calories_kcal",
    "fat_g",
    "saturated_fat_g",
    "sodium_mg",
    "carbohydrates_g",
    "fiber_g",
    "sugar_alcohols_g",
    "net_carbs_g",
    "protein_g",
)

# Sweeteners that are (or contain) sugar alcohols. A recipe using one may
# subtract them from its net carbs, so carbs - fiber alone would be wrong.
_SUGAR_ALCOHOL_SWEETENER_RE = re.compile(
    r"\b(?:erythritol|xylitol|maltitol|sorbitol|isomalt|lactitol|mannitol|swerve|lakanto"
    r"|monk\s*fruit|truvia|pyure|sukrin|sugar\s+alcohols?)\b",
    re.IGNORECASE,
)

_LABEL = "|".join(f"(?:{pattern})" for pattern, _ in _NUTRIENT_NAMES)
_LABEL_FIELDS = [
    (re.compile(rf"^(?:{pattern})$", re.IGNORECASE), f) for pattern, f in _NUTRIENT_NAMES
]

# A number not glued to a previous number or decimal point ("14..2g" is a
# typo, not 2 g), with an optional thousands comma ("1,550").
_NUMBER = r"(?<![\d.])(\d{1,3}(?:,\d{3})+|\d*\.?\d+)"
_UNIT = r"(?:\s*(kcal|cal|mg|grams?|g))?"
# A nutrient name starts a word, or follows a glued amount ("6gCARBOHYDRATES").
_LABEL_START = r"(?:(?<![a-z])|(?<=\dg)|(?<=\dmg))"
# Next to a number, these make it a range or percentage, not an amount.
_RANGE_AFTER_RE = re.compile(r"\s*(?:[-–—]\s*\d|%|to\s+\d)", re.IGNORECASE)
_RANGE_BEFORE_RE = re.compile(r"(?:\d\s*[-–—]|\d\s+to)\s*$", re.IGNORECASE)

# "Calories: ~390", "Protein 22 g", "CALORIES: 76TOTAL FAT", "TOTAL FAT (g) 33" -- a
# name, an optional unit in parentheses, an optional colon and "~"/"about", then
# the number. A unit in parentheses is the field's own (g for fat, mg for sodium).
_LABEL_FIRST_RE = re.compile(
    rf"{_LABEL_START}({_LABEL})\s*(?:\((?:g|mg|kcal)\)\s*)?:?\s*(?:~|about\s+|approx\.?\s+)?"
    rf"{_NUMBER}{_UNIT}",
    re.IGNORECASE,
)
# "268 Calories", "9g Total Fat", "1.2g net carbs".
_NUMBER_FIRST_RE = re.compile(
    rf"{_NUMBER}{_UNIT}\s*({_LABEL})(?![a-z])",
    re.IGNORECASE,
)

# Exchange lists ("Exchanges: 4 1/2 Grain(Starch); 1 Fat") count servings of food
# groups, not grams -- "1 Fat" there is not 1 g of fat.
_EXCHANGES_RE = re.compile(r"\b(?:food\s+)?exchanges\b.*$", re.IGNORECASE)

# "Nutrition Estimate (per muffin):", "✅ Nutrition per Serving (2 pancakes = ½ recipe)",
# "NUTRITION PER 1 SERVING", "NUTRITION INFORMATION: YIELD: 24 ...", "Estimated Nutrition
# (¾ cup serving)", "Nutrition (2 crepes + veggies)", "Nutrition Facts", "Nutrition:".
# Not "Nutritional yeast", "Nutrition note" or "Estimated daily nutrition".
_NUTRITION_HEADING_RE = re.compile(
    r"^(?:estimated\s+)?nutrition(?:al)?"
    r"(?:\s*:.*|\s*\(.*\).*|\s+(?:facts|estimates?|info(?:rmation)?|per\b|data)\b.*)?$",
    re.IGNORECASE,
)

_YIELD_RE = re.compile(r"\b(?:yield|servings)\s*:?\s*(\d+)(?:\.0+)?\b", re.IGNORECASE)
_SERVING_SIZE_RE = re.compile(r"\bserving(?:\s+size)?\s*:\s*([^|:;]+?)\s*(?:\||$)", re.IGNORECASE)
_PER_RE = re.compile(r"\bper\s+(?:1\s+)?([a-z]+(?:\s+[a-z]+)?)", re.IGNORECASE)
_PAREN_RE = re.compile(r"\(([^)]*)\)")
_WHOLE_RECIPE_RE = re.compile(r"\b(?:per|whole|entire)\s+recipe\b", re.IGNORECASE)

METHOD = "Stated in the recipe"


def _strip_leading_symbols(line: str) -> str:
    """'✅ Nutrition ...' / '? Nutrition ...' (an emoji read as '?') -> 'Nutrition ...'."""
    return re.sub(r"^[\W_]+", "", line.strip())


def is_nutrition_heading(line: str) -> bool:
    """True for a short line that heads a nutrition block, such as `Nutrition Facts`."""
    stripped = _strip_leading_symbols(line)
    return len(stripped) <= 100 and bool(_NUTRITION_HEADING_RE.match(stripped))


def _field_for(label: str) -> str:
    label = " ".join(label.split())
    for pattern, field in _LABEL_FIELDS:
        if pattern.match(label):
            return field
    raise ValueError(f"no nutrient field for {label!r}")  # pragma: no cover - every label maps


def _to_number(text: str, unit: str | None, field: str) -> float:
    value = float(text.replace(",", ""))
    unit = (unit or "").lower()
    if unit in ("gram", "grams"):
        unit = "g"
    if field.endswith("_mg") and unit == "g":
        value *= 1000
    elif field.endswith("_g") and unit == "mg":
        value /= 1000
    return value


def _matches(
    text: str, regex: re.Pattern[str], label_group: int, number_group: int, unit_group: int
) -> list[tuple[str, float | None]]:
    """(field, value or None) for each nutrient name/number pair the regex finds."""
    pairs = []
    for match in regex.finditer(text):
        field = _field_for(match.group(label_group))
        before = text[: match.start(number_group)]
        after = text[match.end(number_group) :]
        if _RANGE_AFTER_RE.match(after) or _RANGE_BEFORE_RE.search(before):
            pairs.append((field, None))
        else:
            pairs.append(
                (field, _to_number(match.group(number_group), match.group(unit_group), field))
            )
    return pairs


def find_amounts(text: str) -> dict[str, float | None] | None:
    """
    {field: value} for every nutrient amount in `text`, or None when the text
    states the same nutrient twice with different values (two recipes' sets on
    one line). A range or percentage gives the field the value None.
    """
    text = _EXCHANGES_RE.sub("", text)
    label_first = _matches(text, _LABEL_FIRST_RE, 1, 2, 3)
    number_first = _matches(text, _NUMBER_FIRST_RE, 3, 1, 2)
    pairs = label_first if len(label_first) >= len(number_first) else number_first

    amounts = {}
    for field, value in pairs:
        if field in amounts and amounts[field] != value:
            return None
        amounts[field] = value
    return amounts


def _usable(amounts: dict[str, float | None] | None) -> bool:
    """Calories, or at least two other shown amounts: enough to be worth showing."""
    if not amounts:
        return False
    numbers = [f for f, v in amounts.items() if v is not None and f in NUTRIENT_FIELDS]
    return "calories_kcal" in numbers or len(numbers) >= 2


def is_nutrition_line(line: str) -> bool:
    """
    A line that is itself a nutrition statement, wherever it appears: at
    least two nutrients with plain amounts ("344 calories, 29g fat, 2.5g net
    carbs"). Ranges don't count, so meal-plan estimates ("Breakfast: 540-615
    calories | 40-45 g net carbohydrate") stay where they are.
    """
    amounts = find_amounts(line)
    return bool(amounts) and sum(v is not None for v in amounts.values()) >= 2


def is_continuation_line(line: str) -> bool:
    """A line holding nothing but nutrient amounts ("658mg Sodium"): the rest of
    a nutrition line that wrapped."""
    amounts = find_amounts(line)
    if not amounts:
        return False
    leftover = _NUMBER_FIRST_RE.sub("", _LABEL_FIRST_RE.sub("", line))
    return not re.search(r"[a-z]", leftover, re.IGNORECASE)


def _basis(text: str, recipe_servings: float | None) -> tuple[str | None, str | None, int | None]:
    """(basis, basis_label, servings) from the heading and lines of one set."""
    servings = None
    yield_match = _YIELD_RE.search(text)
    if yield_match and int(yield_match.group(1)) > 0:
        servings = int(yield_match.group(1))

    if _WHOLE_RECIPE_RE.search(text):
        return "recipe", None, servings

    label = None
    size = _SERVING_SIZE_RE.search(text)
    # "Per serving: 355 calories, ..." names no size: the text after the colon
    # is the nutrition itself, not a label.
    if size and not find_amounts(size.group(1)):
        label = size.group(1).strip()
    elif not size:
        for paren in _PAREN_RE.findall(text):
            # Not a unit ("TOTAL FAT (g) 33"), a percentage or amounts.
            if not re.search(r"%|calories", paren, re.IGNORECASE) and not re.fullmatch(
                r"\s*(?:g|mg|kcal|grams?)\s*", paren, re.IGNORECASE
            ):
                label = paren.strip()
                break
    if label is None:
        per = _PER_RE.search(text)
        if per and per.group(1).lower().split()[0] not in ("serving", "servings"):
            label = f"1 {per.group(1).split()[0].lower()}"  # "per slice" -> "1 slice"
        elif per:
            return "serving", None, servings
    if label is not None:
        label = re.sub(r"^per\s+(?:1\s+)?", "1 ", label, flags=re.IGNORECASE)  # "per muffin"
        label = re.sub(r"(\d)([a-z])", r"\1 \2", label, flags=re.IGNORECASE)  # "1eclair"
        if label.lower() in ("1 serving", "serving"):
            label = None
        return "serving", label, servings
    if servings or recipe_servings:
        return "serving", None, servings
    return None, None, servings  # not said: shown as "as stated in the recipe"


def derive_net_carbs(amounts: dict[str, float | None], recipe_text: str = "") -> float | None:
    """
    Net carbs (carbohydrates - fiber - sugar alcohols) for stated amounts that
    don't give them, or None when that isn't safe to work out: carbohydrates
    or fiber not stated as plain numbers, or sugar alcohols not stated while
    the recipe uses a sugar-alcohol sweetener (erythritol, Swerve, ...) --
    its carbohydrates may or may not already leave those out.
    """
    if amounts.get("net_carbs_g") is not None:
        return None
    carbs, fiber = amounts.get("carbohydrates_g"), amounts.get("fiber_g")
    if carbs is None or fiber is None:
        return None
    sugar_alcohols = amounts.get("sugar_alcohols_g")
    if sugar_alcohols is None:
        if "sugar_alcohols_g" in amounts or _SUGAR_ALCOHOL_SWEETENER_RE.search(recipe_text):
            return None
        sugar_alcohols = 0.0
    return round(max(0.0, carbs - fiber - sugar_alcohols), 2)


def parse_stated_nutrition(
    sets: list[list[str]], recipe_servings: float | None = None, recipe_text: str = ""
) -> dict[str, Any] | None:
    """
    The recipe's own nutrition record, or None.

    `sets` holds one list of lines per nutrition statement found in the
    recipe (a "Nutrition" section with its heading, or a single nutrition
    line plus any wrapped continuation). More than one set with different
    amounts means the text mixes recipes, so none of them is used.
    `recipe_text` (ingredients and steps) is checked for sugar-alcohol
    sweeteners before net carbs are worked out.
    """
    parsed = []
    for lines in sets:
        text = " | ".join(line.strip() for line in lines)
        amounts = find_amounts(text)
        if amounts is None:
            return None  # one set states a nutrient twice: two recipes merged
        if _usable(amounts):
            parsed.append((lines, amounts, text))

    if not parsed:
        return None
    if any(amounts != parsed[0][1] for _, amounts, _ in parsed[1:]):
        return None

    lines, amounts, text = parsed[0]
    basis, basis_label, servings = _basis(text, recipe_servings)
    kept = {field: amounts[field] for field in NUTRIENT_FIELDS if field in amounts}
    derived_fields = []
    net_carbs = derive_net_carbs(kept, recipe_text)
    if net_carbs is not None:
        kept["net_carbs_g"] = net_carbs
        derived_fields.append("net_carbs_g")
    return {
        "status": "stated",
        "basis": basis,
        "basis_label": basis_label,
        "servings": servings or recipe_servings,
        "amounts": {field: kept[field] for field in NUTRIENT_FIELDS if field in kept},
        "derived_fields": derived_fields,
        "stated_text": [line.strip() for line in lines],
        "method": METHOD,
        "excluded_ingredients": [],
        "unmatched_ingredients": [],
    }
