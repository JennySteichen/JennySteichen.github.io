"""
Sorting the text of a recipe, from a photographed page or typed, into its parts.

Cookbook pages rarely have headings like "Ingredients" and "Directions": the layout says which
is which. photo_reader.py returns the text block by block, with a blank line between blocks, and
this module decides what each block is from its lines: amounts make it ingredients; bullets,
numbers and cooking verbs make it steps. It joins lines that the page's narrow columns broke,
reads the servings and times, and puts whatever is left (an introduction, a variation, how to
store it) into the notes, so that nothing read is lost.

Fractions such as ¼ are often misread ("¥, cup"). A guess would be worse than a gap, so an
amount that can't be read becomes "?", for the person to fill in from the photo.

Text that was typed (recipe_text.py) is sorted the same way, with three differences: its
amounts are taken as written, its headings are trusted, and a new line is a new ingredient or
step unless it plainly carries on the one before.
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
# Arrows, play buttons and pictures from a website's buttons ("< Back", "Next →", "▶"), which
# are never part of a recipe. Fractions, the degree sign and bullets are kept.
_STRAY_RE = re.compile(
    "[\u2190-\u21ff\u2794-\u27bf\u27f0-\u27ff\u2900-\u297f\u2b00-\u2bff"
    "\u25b2-\u25c5\u2039\u203a\u276e-\u2771\U0001f000-\U0001faff]"
    "|(?<!\\S)(?:[<>]+|[«»‹›]{2,})(?!\\S)"
)

_BULLET_RE = re.compile(r"^(?:[-–—•·«»*+~¢©®°§.]{1,2}\s+|[eo]\s+(?=[A-Z]))(?=\S)")
_CHECKBOX_RE = re.compile(r"^[▢□☐◻❏❑☑✓✔]\s*")  # copied from a website's list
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
MAX_JOINED_CHARACTERS = 600  # no line is joined onto one longer than this, so pasting a
# thousand lines that end in commas stays quick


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
    """The line with amounts the reader got wrong put right, or marked as unread, and without
    arrows; empty when the line was a button."""
    line, strays = _STRAY_RE.subn(" ", line)
    line = " ".join(line.split()).replace("}", ")")
    if strays and len(line.split()) <= 2 and not re.search(r"\d", line):
        return ""  # a button, such as "< Back" or "Next →"
    line = _GLUED_PACKAGE_RE.sub(r"\1 (", _ONE_READ_AS_LETTER_RE.sub("1 ", line))
    line = _HALF_READ_RE.sub(UNREAD_AMOUNT, _UNREAD_MARK_RE.sub(f"{UNREAD_AMOUNT} ", line))
    for pattern in (_MISREAD_RE, _IMPOSSIBLE_RE, _MARK_AND_UNIT_RE):
        line = pattern.sub(f"{UNREAD_AMOUNT} ", line)
    line = _UNREAD_START_RE.sub(rf"\g<1>{UNREAD_AMOUNT} ", line)
    return _UNREAD_INSIDE_RE.sub(f"{UNREAD_AMOUNT} ", line)


def _as_typed(line: str) -> str:
    return _CHECKBOX_RE.sub("", " ".join(line.split())) or line.strip()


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
    return f"{first}{rest}" if re.search(r"[a-z]-$", first[-2:]) else f"{first} {rest}"


def _unfinished(item: str) -> bool:
    """True when the line stops part way, such as at "and" or with a bracket still open."""
    if len(item) > MAX_JOINED_CHARACTERS:
        return False
    return bool(_UNFINISHED_RE.search(item[-12:])) or item.count("(") > item.count(")")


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
    if len(item) > MAX_JOINED_CHARACTERS:
        return False
    bracket_open = item.count("(") > item.count(")")
    if _is_amount(text):  # the next ingredient, unless it ends "(about / 1 cup)"
        return bracket_open and text.count(")") > text.count("(")
    return text[0].islower() or _unfinished(item)


def _carries_on(item: str, text: str) -> bool:
    """True when the typed line `text` can only be the rest of the one before it."""
    return _unfinished(item)


def _typed_kind(lines: list[str], section: str) -> str:
    """What a typed block under a heading is: what the heading says, unless the method starts
    in the list of ingredients with no heading of its own."""
    first = _BULLET_RE.sub("", lines[0])
    method = _STEP_NUMBER_RE.match(first) or (
        starts_with_cooking_verb(first) and len(first.split()) >= 4
    )
    if section == INGREDIENTS and method and not any(map(_is_amount, lines)):
        return STEPS
    return section


def _ingredient_items(lines: list[str], typed: bool) -> list[str]:
    """One entry for each ingredient or label, with broken lines joined."""
    goes_on = _carries_on if typed else _goes_on
    items: list[str] = []
    for line in lines:
        text = _BULLET_RE.sub("", line)
        if _is_list_heading(text):
            items.append(f"{text.rstrip(':')}:")
            continue
        if items and not items[-1].endswith(":") and goes_on(items[-1], text):
            items[-1] = _join(items[-1], text)
        else:
            items.append(text)
    return items


def _step_items(lines: list[str], typed: bool) -> list[str]:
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
        next_sentence = bool(items) and (
            not line[0].islower() and (not marked or items[-1][-1] in ".!?:")
            if typed
            else not marked and items[-1][-1] in ".!" and starts_with_cooking_verb(line)
        )
        if fresh or bullet or number or next_sentence or len(items[-1]) > MAX_JOINED_CHARACTERS:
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


def _sections(
    block: list[str], promised: str | None, typed: bool
) -> list[tuple[str | None, list[str]]]:
    """A block cut at its headings, each piece with the section its heading names (the first
    with `promised`, the section so far)."""
    sections: list[tuple[str | None, list[str]]] = [(promised, [])]
    for line in block:
        words = len(line.split())
        heading = detect_section_headers(line) if words <= 4 else None
        if heading in (INGREDIENTS, STEPS):
            sections.append((heading, []))
        elif typed and (heading or (words <= 3 and _ASIDE_RE.match(line))):
            sections.append((OTHER, [line]))  # "Notes", "Nutrition": the end of the steps
        else:
            sections[-1][1].append(line)
    return sections


def _continues(piece: list[str], before: str, parts: PageParts) -> bool:
    """True when a block is the rest of a step that a column or a page broke off."""
    return (
        before == STEPS
        and bool(parts.steps)
        and parts.steps[-1][-1] not in ".!?:"
        and piece[0][0].islower()
    )


def _next_step(piece: list[str], parts: PageParts) -> bool:
    """True when a block starts with the next step's number ("4 open the lid" after step 3),
    even if the photo lost the capital letter or the steps went on to another page."""
    number = re.match(r"(\d{1,2})\b", piece[0])
    last = re.match(r"(\d{1,2})\)", parts.steps[-1]) if parts.steps else None
    return bool(number and last) and int(number[1]) == int(last[1]) + 1


def _typed_title(blocks: list[list[str]]) -> str | None:
    """In typed text, the first line that is a block by itself and could be the title, before
    any ingredient or heading: "Grandma's Cornbread" after a greeting."""
    for block in blocks:
        first = block[0]
        if _is_amount(first) or detect_section_headers(first):
            return None
        rest = block[1:2]
        if _could_open(first) and all(_is_amount(x) or _ABOUT_RE.match(x) for x in rest):
            return first  # by itself, or over the servings or the first ingredient
    return None


def _could_open(line: str) -> bool:
    """True for a first line that can be a recipe's name: not a sentence such as a greeting."""
    return _can_be_title(line) and not line.endswith(("!", "?")) and not _is_step(line)


def sort_page(text: str, title: str | None = None, typed: bool = False) -> PageParts:
    """Sort the text of a page, or of two pages in order, into the parts of a recipe.

    Args:
        text: The lines read, with a blank line between blocks.
        title: The line in the largest letters, when there was one; otherwise the page's
            first line is used if it looks like a title.
        typed: The text was typed, not read from a photo (see the module docstring).
    """
    if title and not _can_be_title(title):
        title = None  # "Variations", on the second page of a recipe
    parts = PageParts(title=title)
    tidy = _as_typed if typed else _tidy
    blocks = [
        [tidied for line in block.splitlines() if line.strip() and (tidied := tidy(line))]
        for block in re.split(r"\n\s*\n", text)
    ]
    blocks = [block for block in blocks if block]  # a block that was only a button
    if title:
        blocks = _without_title(blocks, _tidy(title))
    elif blocks and blocks[0] and (typed or _PLAIN_WORDS_RE.match(blocks[0][0])):
        first = blocks[0][0]
        if _could_open(first):
            parts.title = first
            blocks[0] = blocks[0][1:]
        elif typed and (found := _typed_title(blocks)):
            parts.title = found
            blocks = _without_title(blocks, found)

    before, promised = OTHER, None
    for block in blocks:
        sections = _sections(block, promised, typed)
        promised = sections[-1][0]
        for section, lines in sections:
            rest = _take_details(lines, parts)
            for piece in _split_block(rest) if rest else []:
                if _continues(piece, before, parts) or _next_step(piece, parts):
                    kind = STEPS
                elif typed and section:
                    kind = _typed_kind(piece, section)
                    promised = kind if promised == section else promised
                else:
                    kind = _kind(piece, before, section)
                if kind == INGREDIENTS:
                    parts.ingredients += _ingredient_items(piece, typed)
                elif kind == STEPS:
                    steps = _step_items(piece, typed)
                    if _continues(piece, before, parts):
                        parts.steps[-1] = _join(parts.steps[-1], steps.pop(0))
                    parts.steps += steps
                elif len(piece) == 1 and detect_section_headers(piece[0]):
                    pass  # a heading such as "Nutrition", whose lines were taken
                elif typed or len(_WORD_RE.findall(" ".join(piece))) >= 3:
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
