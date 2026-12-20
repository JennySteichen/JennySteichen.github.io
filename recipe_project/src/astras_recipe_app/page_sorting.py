"""
Sorting the text of a photographed page into the parts of a recipe.

Cookbook pages rarely have headings like "Ingredients" and "Directions": the layout says which
is which. photo_reader.py returns the text block by block, with a blank line between blocks, and
this module decides what each block is from its lines: amounts make it ingredients; bullets,
numbers and cooking verbs make it steps. It joins lines that the page's narrow columns broke,
reads the servings and times, and puts whatever is left (an introduction, a variation, how to
store it) into the notes, so that nothing read is lost.

Fractions such as ¼ are often misread ("¥, cup"). A guess would be worse than a gap, so an
amount that can't be read becomes "?", for the person to fill in from the photo.
"""

import re
from dataclasses import dataclass, field

from astras_recipe_app.ingredient_parsing import is_ingredient_heading
from astras_recipe_app.recipe_ingest import (
    detect_section_headers,
    parse_servings,
    starts_with_cooking_verb,
    starts_with_quantity,
)
from astras_recipe_app.stated_nutrition import is_nutrition_line

UNREAD_AMOUNT = "?"
INGREDIENTS, STEPS, OTHER = "ingredients", "instructions", "other"

_UNITS = (
    r"(?:cups?|teaspoons?|tablespoons?|tsp|tbsp|ounces?|oz|pounds?|lbs?|pints?|quarts?|inch(?:es)?)"
    r"(?![a-z])"
)
_FRACTIONS = "¼½¾⅓⅔⅛⅜⅝⅞"
# A readable amount, alone: "2", "1½", "1 1/2", "2-3".
_AMOUNT = rf"(?:\d+(?:[\s-]\d+/\d+|/\d+|[-–.]\d+)?\s?[{_FRACTIONS}]?|[{_FRACTIONS}])"
_AMOUNT_AND_UNIT_RE = re.compile(rf"^{_AMOUNT}[\s-]*{_UNITS}", re.IGNORECASE)
# Up to four characters that aren't a readable amount, before a unit: "¥, cup", "2h cups".
_UNREAD_START_RE = re.compile(
    rf"^(?!{_AMOUNT}\s)(?!(?:an?|one|two|half|or|and|of|the|to|per|each|few)\s)"
    rf"(\d?)(?<!\d(?=,))\S{{1,4}}\s+(?={_UNITS})",
    re.IGNORECASE,
)
_UNREAD_INSIDE_RE = re.compile(rf"(?<=\s)(?:[^\w\s(&.,-]{{1,3}}|[YV]),?\s+(?={_UNITS})")
# "¥, medium-size onion": a mark that starts no word, where an amount belongs.
_UNREAD_MARK_RE = re.compile(r"^[¥%/'‘’“”]+\d?[,.]?\s+(?=[a-z])")
# A fraction read as a whole number gives itself away: "4 cup" and "14 cup" would be "cups".
# So do "1/4 cups" and "24 cups", which were 1¼ and 2½.
_MISREAD_RE = re.compile(
    r"(?<![\d/.,⁄½¼¾⅓⅔⅛-])(?<!\d\s)"
    r"(?:(?!1\s)\d+\s+(?=(?:cup|teaspoon|tablespoon)\b)"
    r"|(?:1/\d|[1-9][2-48])\s+(?=(?:cups|teaspoons|tablespoons)\b))",
    re.IGNORECASE,
)
_HALF_READ_RE = re.compile(r"(?<![\w/])\d/(?=[\s-])")  # "1/-inch"
_IMPOSSIBLE_RE = re.compile(rf"(?<![\w/])(?:[5-9]/[2-4]|/\d)\s+(?={_UNITS})")  # "7/4 cup", "/2 cup"
_MARK_AND_UNIT_RE = re.compile(rf"^[^\w\s(&.-]{{1,2}}(?={_UNITS})", re.IGNORECASE)  # "‘cup"
_DURATION_RE = re.compile(r"^\d+\s*(?:minutes?|mins?|hours?|hrs?|days?)\b", re.IGNORECASE)
_SMUDGE_RE = re.compile(r"[*~|{}\[\]\\”“]")
_ONE_READ_AS_LETTER_RE = re.compile(r"^[il|1]\s?(?=(?:table|tea)spoons?\b)")
_GLUED_PACKAGE_RE = re.compile(r"^(\d+)\((?=\d)")  # "1(15-ounce) can"

_BULLET_RE = re.compile(r"^(?:[-–—•·«»*+~¢©®°§.]{1,2}\s+|[eo]\s+(?=[A-Z]))(?=\S)")
_STEP_LABEL_RE = re.compile(r"^step\s*\d+\s*[.:)]?\s*", re.IGNORECASE)
_STEP_NUMBER_RE = re.compile(r"^(\d{1,2})[.)]?\s+(?=[A-Z])")
_ASIDE_RE = re.compile(
    r"^(?:variations?|notes?|tips?|to (?:store|reheat|freeze)|make ahead)\b", re.IGNORECASE
)
_ABOUT_RE = re.compile(
    r"^(?:yields?|makes|serves|servings|prep(?:aration)?\s+time|cook(?:ing)?\s+time"
    r"|total\s+time)\b",
    re.IGNORECASE,
)
_TIME = r"\s*:?\s*(?:(\d+)\s*(?:hours?|hrs?))?\s*(?:(\d+)\s*(?:minutes?|mins?))?"
_PREP_RE = re.compile(rf"\bprep(?:aration)?\s+time{_TIME}", re.IGNORECASE)
_COOK_RE = re.compile(rf"\bcook(?:ing)?\s+time{_TIME}", re.IGNORECASE)
_ONE_EACH_RE = re.compile(r"^(?:yields?|makes)\b\D{0,10}(\d+)\b.*\b1 per serving", re.IGNORECASE)
_PAGE_FURNITURE_RE = re.compile(r"^(?:recipe continue\w*|continued.*|page \d+)\W*$", re.IGNORECASE)
_UNFINISHED_RE = re.compile(r"(?:,|-|\b(?:or|and|of|with|such as|plus|the|a|an|to|for|into))$")
_WORD_RE = re.compile(r"[A-Za-z]{3,}")
_PLAIN_WORDS_RE = re.compile(r"^[A-Z][^\W\d_]*(?:[ '’&,()-]+[^\W\d_]+)*[)]?$")
# An amount, the author or a label ("Variations", on the second page of a recipe).
_NOT_A_TITLE_RE = re.compile(rf"[\d?{_FRACTIONS}]|by\s|{_ASIDE_RE.pattern}", re.IGNORECASE)

MAX_TITLE_WORDS = 10
MAX_INGREDIENT_CHARACTERS = 45  # a line in a list of ingredients that gives no amount


@dataclass
class PageParts:
    """What a page says, sorted. Anything not found is None or empty."""

    title: str | None = None
    servings: int | None = None
    prep_minutes: int | None = None
    cook_minutes: int | None = None
    ingredients: list[str] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    nutrition: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _tidy(line: str) -> str:
    """The line with amounts the reader got wrong put right, or marked as unread."""
    line = " ".join(line.split()).replace("}", ")")
    line = _GLUED_PACKAGE_RE.sub(r"\1 (", _ONE_READ_AS_LETTER_RE.sub("1 ", line))
    line = _HALF_READ_RE.sub(UNREAD_AMOUNT, _UNREAD_MARK_RE.sub(f"{UNREAD_AMOUNT} ", line))
    for pattern in (_MISREAD_RE, _IMPOSSIBLE_RE, _MARK_AND_UNIT_RE):
        line = pattern.sub(f"{UNREAD_AMOUNT} ", line)
    line = _UNREAD_START_RE.sub(rf"\g<1>{UNREAD_AMOUNT} ", line)
    return _UNREAD_INSIDE_RE.sub(f"{UNREAD_AMOUNT} ", line)


def _is_step(line: str) -> bool:
    """True when a step starts here: a label, a number, or a cooking verb, bullet or not."""
    if _STEP_LABEL_RE.match(line):
        return True
    bullet = _BULLET_RE.match(line)
    text = line[bullet.end() :] if bullet else line
    number = _STEP_NUMBER_RE.match(text)
    if number:
        text = text[number.end() :]
        return starts_with_cooking_verb(text) or len(text.split()) >= 6
    if starts_with_quantity(text) or text.startswith(UNREAD_AMOUNT):
        return False
    if bullet:
        return starts_with_cooking_verb(text) or len(text.split()) >= 5
    return starts_with_cooking_verb(text) and len(text.split()) >= 4


def _is_amount(line: str) -> bool:
    """True when the line starts with an amount of something, bullet or not."""
    text = _BULLET_RE.sub("", line)
    if _DURATION_RE.match(text):
        return False
    if _AMOUNT_AND_UNIT_RE.match(text) or text.startswith(UNREAD_AMOUNT):
        return True
    return starts_with_quantity(text) and not _is_step(line)


def _join(first: str, rest: str) -> str:
    """Two halves of a line the page broke: "low-" and "sodium tamari" make one word."""
    return f"{first}{rest}" if re.search(r"[a-z]-$", first) else f"{first} {rest}"


def _split_block(lines: list[str]) -> list[list[str]]:
    """Cut a block that runs a title, a list and the steps together: before its first amount,
    and at the first step after its last one."""
    amounts = [i for i, line in enumerate(lines) if _is_amount(line)]
    if len(amounts) < 2:
        return [lines]
    start = amounts[0]
    while start and _is_list_heading(lines[start - 1]):
        start -= 1
    after = range(amounts[-1] + 1, len(lines))
    end = next((i for i in after if _is_step(lines[i])), len(lines))
    return [part for part in (lines[:start], lines[start:end], lines[end:]) if part]


def _is_list_heading(line: str) -> bool:
    """ "Optional toppings:" or "SPINACH CURRY": a label inside a list of ingredients."""
    return is_ingredient_heading(line) or (line.isupper() and len(line.split()) <= 5)


def _kind(lines: list[str], before: str, promised: str | None) -> str:
    """What a block is.

    Args:
        lines: The block's lines.
        before: What the block before it was.
        promised: The section named by a heading above it, if the page has any.
    """
    if _ASIDE_RE.match(lines[0]):
        return OTHER
    amounts, steps = sum(map(_is_amount, lines)), sum(map(_is_step, lines))
    if amounts > steps and (amounts >= 2 or len(lines) <= 3 or promised == INGREDIENTS):
        return INGREDIENTS
    if steps:
        return STEPS
    if promised:
        return promised
    short = all(
        len(line) <= MAX_INGREDIENT_CHARACTERS
        and not line.endswith(".")
        and not _SMUDGE_RE.search(line)
        for line in lines
    )
    return INGREDIENTS if before == INGREDIENTS and short else OTHER


def _goes_on(item: str, text: str) -> bool:
    """True when `text` is the rest of the ingredient `item`, which the page broke."""
    bracket_open = item.count("(") > item.count(")")
    if _is_amount(text):  # the next ingredient, unless it ends "(about / 1 cup)"
        return bracket_open and text.count(")") > text.count("(")
    return bracket_open or text[0].islower() or bool(_UNFINISHED_RE.search(item))


def _ingredient_items(lines: list[str]) -> list[str]:
    """One entry for each ingredient or label, with broken lines joined."""
    items: list[str] = []
    for line in lines:
        text = _BULLET_RE.sub("", line)
        if _is_list_heading(text):
            items.append(f"{text.rstrip(':')}:")
            continue
        if items and not items[-1].endswith(":") and _goes_on(items[-1], text):
            items[-1] = _join(items[-1], text)
        else:
            items.append(text)
    return items


def _step_items(lines: list[str]) -> list[str]:
    """One entry for each step, with broken lines joined."""
    marked = any(
        _BULLET_RE.match(line) or _STEP_LABEL_RE.match(line) or _STEP_NUMBER_RE.match(line)
        for line in lines
    )
    items: list[str] = []
    fresh = True
    for line in lines:
        label = _STEP_LABEL_RE.match(line)
        if label:
            line = line[label.end() :]
            fresh = True
            if not line:
                continue
        bullet, number = _BULLET_RE.match(line), _STEP_NUMBER_RE.match(line)
        if bullet:
            line = line[bullet.end() :]
        elif number:
            line = f"{number[1]}) {line[number.end() :]}"
        next_sentence = (
            not marked and items and items[-1][-1] in ".!" and starts_with_cooking_verb(line)
        )
        if fresh or bullet or number or next_sentence:
            items.append(line)
        else:
            items[-1] = _join(items[-1], line)
        fresh = False
    return items


def _minutes(found: re.Match[str] | None) -> int | None:
    if found is None or not any(found.groups()):
        return None
    return int(found[1] or 0) * 60 + int(found[2] or 0)


def _take_details(lines: list[str], parts: PageParts) -> list[str]:
    """Read the servings, times and nutrition into `parts`; returns the other lines."""
    rest: list[str] = []
    detail = False
    for line in lines:
        if detail and (line[0].islower() or line[0] == "("):
            continue  # the end of a broken "Yield" line
        detail = bool(_ABOUT_RE.match(line)) or parse_servings(line) is not None
        if detail:
            each = _ONE_EACH_RE.match(line)
            servings = int(each[1]) if each else parse_servings(line)
            parts.servings = parts.servings or servings
            parts.prep_minutes = parts.prep_minutes or _minutes(_PREP_RE.search(line))
            parts.cook_minutes = parts.cook_minutes or _minutes(_COOK_RE.search(line))
            if not (servings or _PREP_RE.search(line) or _COOK_RE.search(line)):
                parts.notes.append(line)  # "Makes 24 cookies"
        elif is_nutrition_line(line):
            parts.nutrition.append(line)
        elif not _PAGE_FURNITURE_RE.match(line):
            rest.append(line)
    return rest


def _without_title(blocks: list[list[str]], title: str) -> list[list[str]]:
    """The blocks without the line, or the two lines, that make up the title."""
    for number, lines in enumerate(blocks):
        for i in range(len(lines)):
            for end in (i + 1, i + 2):
                if " ".join(lines[i:end]) == title:
                    return [*blocks[:number], lines[:i] + lines[end:], *blocks[number + 1 :]]
    return blocks


def sort_page(text: str, title: str | None = None) -> PageParts:
    """Sort the text of a page into the parts of a recipe.

    Args:
        text: The lines read, with a blank line between blocks.
        title: The line in the largest letters, when there was one; otherwise the page's
            first line is used if it looks like a title.
    """
    if title and not _can_be_title(title):
        title = None  # "Variations", on the second page of a recipe
    parts = PageParts(title=title)
    blocks = [
        [_tidy(line) for line in block.splitlines() if line.strip()]
        for block in re.split(r"\n\s*\n", text)
    ]
    if title:
        blocks = _without_title(blocks, _tidy(title))
    elif blocks and blocks[0] and _PLAIN_WORDS_RE.match(blocks[0][0]):
        first = blocks[0][0]
        if _can_be_title(first) and not _is_step(first):
            parts.title = first
            blocks[0] = blocks[0][1:]

    before, promised = OTHER, None
    for block in blocks:
        sections: list[tuple[str | None, list[str]]] = [(promised, [])]
        for line in block:  # a heading starts a new block, and says what it is
            heading = detect_section_headers(line) if len(line.split()) <= 4 else None
            if heading in (INGREDIENTS, STEPS):
                promised = heading
                sections.append((heading, []))
            else:
                sections[-1][1].append(line)
        for section, lines in sections:
            rest = _take_details(lines, parts)
            for piece in _split_block(rest) if rest else []:
                kind = _kind(piece, before, section)
                if kind == INGREDIENTS:
                    parts.ingredients += _ingredient_items(piece)
                elif kind == STEPS:
                    parts.steps += _step_items(piece)
                elif len(_WORD_RE.findall(" ".join(piece))) >= 3:
                    parts.notes.append(_paragraph(piece))
                before = kind
    return parts


def _can_be_title(line: str) -> bool:
    return (
        len(line) > 2
        and len(line.split()) <= MAX_TITLE_WORDS
        and not line.endswith((".", ",", ":"))
        and not _NOT_A_TITLE_RE.match(line)
        and not detect_section_headers(line)
    )


def _paragraph(lines: list[str]) -> str:
    joined = lines[0]
    for line in lines[1:]:
        joined = _join(joined, line)
    return joined
