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
"""

import re

# Schema field for each nutrient name, most specific first: "net carbs" must
# win over "carbs", "saturated fat" over "fat".
_NUTRIENT_NAMES = [
    (r"net\s+carb(?:ohydrate)?s?", "net_carbs_g"),
    (r"(?:total\s+)?carb(?:ohydrate)?s?", "carbohydrates_g"),
    (r"(?:dietary\s+)?fib(?:er|re)", "fiber_g"),
    (r"(?:total\s+)?sugars?", "sugar_g"),
    (r"protein", "protein_g"),
    (r"sat(?:urated)?\.?\s+fat", "saturated_fat_g"),
    (r"(?:total\s+)?fat", "fat_g"),
    (r"sodium", "sodium_mg"),
    (r"cholesterol", "cholesterol_mg"),
    (r"calories|kcal|cals?\b", "calories_kcal"),
]

# Every field a stated or calculated nutrition record can carry.
NUTRIENT_FIELDS = (
    "calories_kcal",
    "carbohydrates_g",
    "net_carbs_g",
    "fiber_g",
    "sugar_g",
    "sugar_alcohols_g",
    "protein_g",
    "fat_g",
    "saturated_fat_g",
    "sodium_mg",
    "cholesterol_mg",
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

# "Calories: ~390", "Protein 22 g", "CALORIES: 76TOTAL FAT" -- a name, an optional
# colon and "~"/"about", then the number.
_LABEL_FIRST_RE = re.compile(
    rf"{_LABEL_START}({_LABEL})\s*:?\s*(?:~|about\s+|approx\.?\s+)?{_NUMBER}{_UNIT}",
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


def _strip_leading_symbols(line):
    """'✅ Nutrition ...' / '? Nutrition ...' (an emoji read as '?') -> 'Nutrition ...'."""
    return re.sub(r"^[\W_]+", "", line.strip())


def is_nutrition_heading(line):
    stripped = _strip_leading_symbols(line)
    return len(stripped) <= 100 and bool(_NUTRITION_HEADING_RE.match(stripped))


def _field_for(label):
    label = " ".join(label.split())
    for pattern, field in _LABEL_FIELDS:
        if pattern.match(label):
            return field
    return None  # pragma: no cover - every label alternative maps to a field


def _to_number(text, unit, field):
    value = float(text.replace(",", ""))
    unit = (unit or "").lower()
    if field.endswith("_mg") and unit == "g":
        value *= 1000
    elif field.endswith("_g") and unit == "mg":
        value /= 1000
    return value


def _matches(text, regex, label_group, number_group, unit_group):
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


def find_amounts(text):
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


def _usable(amounts):
    """Calories, or at least two other amounts: enough to be worth showing."""
    if not amounts:
        return False
    numbers = [f for f, v in amounts.items() if v is not None]
    return "calories_kcal" in numbers or len(numbers) >= 2


def is_nutrition_line(line):
    """
    A line that is itself a nutrition statement, wherever it appears: at
    least two nutrients with plain amounts ("344 calories, 29g fat, 2.5g net
    carbs"). Ranges don't count, so meal-plan estimates ("Breakfast: 540-615
    calories | 40-45 g net carbohydrate") stay where they are.
    """
    amounts = find_amounts(line)
    return bool(amounts) and sum(v is not None for v in amounts.values()) >= 2


def is_continuation_line(line):
    """A line holding nothing but nutrient amounts ("658mg Sodium"): the rest of
    a nutrition line that wrapped."""
    amounts = find_amounts(line)
    if not amounts:
        return False
    leftover = _NUMBER_FIRST_RE.sub("", _LABEL_FIRST_RE.sub("", line))
    return not re.search(r"[a-z]", leftover, re.IGNORECASE)


def _basis(text, recipe_servings):
    """(basis, basis_label, servings) from the heading and lines of one set."""
    servings = None
    yield_match = _YIELD_RE.search(text)
    if yield_match and int(yield_match.group(1)) > 0:
        servings = int(yield_match.group(1))

    if _WHOLE_RECIPE_RE.search(text):
        return "recipe", None, servings

    label = None
    size = _SERVING_SIZE_RE.search(text)
    if size:
        label = size.group(1).strip()
    else:
        for paren in _PAREN_RE.findall(text):
            if not re.search(r"%|calories", paren, re.IGNORECASE):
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


def parse_stated_nutrition(sets, recipe_servings=None):
    """
    The recipe's own nutrition record, or None.

    `sets` holds one list of lines per nutrition statement found in the
    recipe (a "Nutrition" section with its heading, or a single nutrition
    line plus any wrapped continuation). More than one set with different
    amounts means the text mixes recipes, so none of them is used.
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
    return {
        "status": "stated",
        "basis": basis,
        "basis_label": basis_label,
        "servings": servings or recipe_servings,
        "amounts": {field: amounts.get(field) for field in NUTRIENT_FIELDS if field in amounts},
        "stated_text": [line.strip() for line in lines],
        "method": METHOD,
        "excluded_ingredients": [],
        "unmatched_ingredients": [],
    }
