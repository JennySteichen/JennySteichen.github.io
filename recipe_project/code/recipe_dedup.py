"""
Local recipe file deduplication.

Implements docs/LOCAL_RECIPE_FILE_DEDUPLICATION_POLICY.md:

1. Parse supported local source files into individual recipe records
   (read-only; uses the same parser as recipe_ingest.py).
2. Find candidate pairs (same normalized title, same source filename, or
   strongly overlapping ingredient lines) and classify each pair as an exact
   duplicate, a compatible richer copy, a spelling variant (same recipe, one
   copy misspelled), a dietary adaptation, a materially different same-name
   recipe, or ambiguous.
3. Write a read-only candidate report (JSON + Markdown).
4. Optionally write a consolidated collection to a new, empty folder. Only
   exact duplicates, compatible richer copies and spelling variants are merged; everything else
   is kept separate. Every record keeps references to all its source files.

Source files are never modified. This module does not touch the app or its
database.

Run from recipe_project/code:
    python recipe_dedup.py --report_dir <dir> [--consolidated_dir <new empty dir>]
"""

from __future__ import annotations

import argparse
import copy
import json
import logging
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from functools import cache
from itertools import combinations
from pathlib import Path

from spellchecker import SpellChecker

import recipe_ingest
from calculate_nutrition import calculate_recipe_nutrition, load_or_build_index
from config_utils import DEFAULT_CONFIG_PATH, load_config
from formatting_utils import SectionRules
from logging_utils import configure_logging
from recipe_ingest import compute_content_hash, generate_id, is_source_candidate
from schema_validator import validate_recipe

logger = logging.getLogger(__name__)

# Pair categories, in the order the policy lists them.
EXACT = "exact_duplicate"
RICHER = "compatible_richer"
ADAPTATION = "dietary_adaptation"
DIFFERENT = "materially_different"
AMBIGUOUS = "ambiguous"
SPELLING = "spelling_variant"  # same recipe; one copy has spelling mistakes

# Spelling variants: at most this many adjacent differing words, each pair
# at least this alike ("togwther"/"together" is 0.875, "salt"/"sugar" 0.44).
MAX_SPELLING_RUN = 3
SPELLING_SIMILARITY = 0.7

# Thresholds. Kept conservative: anything not clearly a duplicate or a
# compatible richer copy goes to review.
CANDIDATE_LINE_JACCARD = 0.6  # differently titled recipes: shared ingredient lines
NEAR_LINE_JACCARD = 0.8  # "almost exact": ingredient lines
NEAR_INSTRUCTION_RATIO = 0.9  # "almost exact": instruction wording
DIFFERENT_NAME_OVERLAP = 0.5  # same title: ingredient names below this -> different
SAME_INGREDIENTS_OVERLAP = 0.8  # ...unless the ingredients are mostly the same
SAME_METHOD_RATIO = 0.6  # instructions at least this similar -> same method
DIFFERENT_METHOD_RATIO = 0.3  # instructions below this -> different method
MIN_METHOD_WORDS = 20  # need this much text on both sides to judge the method
RELATED_SHARED_LINES = 3  # this many identical ingredient lines -> related copies

UNIT_ALIASES = {
    "c": "cup",
    "cups": "cup",
    "tbsp": "tbsp",
    "tbs": "tbsp",
    "tbl": "tbsp",
    "tablespoon": "tbsp",
    "tablespoons": "tbsp",
    "t": "tsp",
    "tsp": "tsp",
    "teaspoon": "tsp",
    "teaspoons": "tsp",
    "ounce": "oz",
    "ounces": "oz",
    "lbs": "lb",
    "pound": "lb",
    "pounds": "lb",
    "grams": "g",
    "gram": "g",
}
UNIT_WORDS = set(UNIT_ALIASES.values()) | {
    "oz",
    "lb",
    "g",
    "kg",
    "ml",
    "l",
    "pinch",
    "pinches",
    "clove",
    "cloves",
    "can",
    "cans",
    "pkg",
    "package",
    "stick",
    "sticks",
    "dash",
    "handful",
    "sprinkles",
}
# Descriptive words dropped when deriving an ingredient's name for overlap.
PREP_WORDS = {
    "chopped",
    "minced",
    "crushed",
    "diced",
    "sliced",
    "grated",
    "fresh",
    "large",
    "small",
    "medium",
    "optional",
    "whole",
    "ground",
    "dried",
    "of",
    "or",
    "and",
    "a",
    "about",
}

# Where a fraction character directly follows a whole number ("1½").
_GLUED_FRACTION_RE = re.compile(r"(?<=\d)(?=[¼-¾⅐-⅞])")
_HYPHENATED_MIXED_RE = re.compile(r"(?<![\d/.])(\d+)-(\d+/\d+)")  # "1-1/2"
# Capital "T" after an amount is a tablespoon; "t" is a teaspoon.
_TABLESPOON_T_RE = re.compile(r"(?<=[\d¼-¾⅐-⅞])(\s*)T(?![A-Za-z-])")
# A number with its fraction, decimal or range parts; ".5"; or a word.
_AMOUNT_TOKEN_RE = re.compile(r"\d+(?:(?:\.|\s*[-–—/]\s*)\d+)*|(?<![\w.])\.\d+|[a-z][a-z0-9]*")

# Titles that are section labels or template fields, not recipe names.
_JUNK_TITLE_RE = re.compile(
    r"^(?:category\b.*|ingredients?|instructions|directions|method|notes?|"
    r"main preparation|early preparation|untested recipe|recipe feedback form)$"
)
_TITLE_PREFIX_RE = re.compile(r"^\s*(?:title|recipe)\s*:\s*", re.IGNORECASE)
_STEP_NUMBER_RE = re.compile(r"^\s*(?:step\s*)?\d+\s*[.)]\s+", re.IGNORECASE)
# PDF running headers/footers ("The Art of Flavor July 10, 2007 Page 17 of 47")
# are page layout, not recipe content.
_PAGE_FOOTER_RE = re.compile(r"\bpage\s+\d+\s+of\s+\d+\b", re.IGNORECASE)
_FILE_COPY_SUFFIX_RE = re.compile(r"(?:\s*\(\d+\)|\s*-?\s*copy|[\s_-]*v?\d+)$")

# A dietary adaptation must say the *recipe* becomes that diet:
#   "... to make this nut-free", "For egg-free substitute, use ...",
#   "For a vegan version: ...", "VEGETARIANS: Skip the chicken ...".
# A diet word describing one ingredient ("1 cup gluten-free flour",
# "(or use vegan gelatin)") or a label ("Cuisine: Gluten-free") is not an
# adaptation; the policy forbids inferring one from an ambiguous note.
_DIET = r"(?P<diet>(?:egg|dairy|gluten|nut|soy|grain)[- ]?free|vegans?|vegetarians?)"
_ADAPTATION_RES = [
    re.compile(rf"\bto make (?:this|it|the recipe)(?: recipe)? {_DIET}\b", re.IGNORECASE),
    re.compile(
        rf"\bfor (?:an? |the )?{_DIET}(?: (?:version|option|substitute|substitution|"
        r"alternative|recipe))?\s*[:,]",
        re.IGNORECASE,
    ),
    re.compile(rf"^\W*{_DIET}(?: (?:version|option))?\s*:\s*\w", re.IGNORECASE),
]
_OPTIONAL_RE = re.compile(r"\boptional\b|\bto taste\b|\bfor (?:garnish|serving)\b", re.IGNORECASE)


# -------------------------
# Normalization
# -------------------------


def _clean_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("­", "-").replace("﻿", "")
    return text.lower()


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", _clean_text(text))


def _amount_tokens(text: str) -> list[str]:
    """
    Like _tokens, but each amount stays one token, so "1/2", "1-2", "1.5" and
    "1 2" all differ. The same amount written another way still matches:
    "1½" and "1-1/2" read as "1 1/2", and ".5" as "0.5".
    """
    text = _TABLESPOON_T_RE.sub(r"\1 tbsp", text)  # before lowercasing loses it
    text = _GLUED_FRACTION_RE.sub(" ", text)  # NFKC alone turns "1½" into "11/2"
    text = _clean_text(text).replace("⁄", "/")
    text = _HYPHENATED_MIXED_RE.sub(r"\1 \2", text)
    return [
        "0" + t if t.startswith(".") else re.sub(r"\s", "", re.sub(r"[–—]", "-", t))
        for t in _AMOUNT_TOKEN_RE.findall(text)
    ]


def normalize_title(title: str) -> str:
    """Comparable title key; empty string for section labels and template fields."""
    if "(cid:" in title:
        return ""  # PDF text with undecodable fonts
    title = unicodedata.normalize("NFKC", title).replace("﻿", "")
    title = _TITLE_PREFIX_RE.sub("", title)
    title = re.sub(r"\(.*?\)", " ", title)
    key = " ".join(_tokens(title))
    if len(key) < 3 or _JUNK_TITLE_RE.match(key):
        return ""
    return key


def normalize_file_stem(path: str) -> str:
    stem = Path(path).name.split(".")[0].lower()
    stem = _FILE_COPY_SUFFIX_RE.sub("", stem)
    return "".join(_tokens(stem))


def normalize_ingredient_line(raw: str) -> str:
    """Formatting-insensitive form of an ingredient line ('' for separators and page footers)."""
    if _PAGE_FOOTER_RE.search(raw):
        return ""
    return " ".join(UNIT_ALIASES.get(t, t) for t in _amount_tokens(raw))


def ingredient_name(raw: str) -> str:
    """Rough ingredient name for overlap: no amounts, units, prep words or notes."""
    text = re.sub(r"\(.*?\)", " ", raw).split(",")[0]
    words = [
        UNIT_ALIASES.get(t, t)
        for t in _tokens(text)
        if not t.isdigit() and UNIT_ALIASES.get(t, t) not in UNIT_WORDS and t not in PREP_WORDS
    ]
    return " ".join(words)


def instruction_words(lines: list[str]) -> tuple[str, ...]:
    """
    Instructions as one word sequence, so line wrapping, step numbering and
    page footers don't matter.
    """
    words: list[str] = []
    for line in lines:
        if _PAGE_FOOTER_RE.search(line):
            continue
        words.extend(_amount_tokens(_STEP_NUMBER_RE.sub("", line)))
    return tuple(words)


def find_adaptations(lines: list[str]) -> list[tuple[str, str]]:
    """(tag, line) for every line that explicitly documents a dietary adaptation."""
    found = []
    for line in lines:
        tags: list[str] = []
        for pattern in _ADAPTATION_RES:
            for match in pattern.finditer(line):
                tag = _diet_tag(match.group("diet"))
                if tag not in tags:
                    tags.append(tag)
        found.extend((tag, line.strip()) for tag in tags)
    return found


def _diet_tag(word: str) -> str:
    """'Egg free' / 'egg-free' -> 'egg-free'; 'VEGETARIANS' -> 'vegetarian'."""
    word = word.lower()
    if word.startswith("vegan"):
        return "vegan"
    if word.startswith("vegetarian"):
        return "vegetarian"
    return re.sub(r"[- ]?free$", "-free", word)


# -------------------------
# Per-recipe features
# -------------------------


@dataclass
class Features:
    index: int
    title_key: str
    stem_key: str
    servings: float | None
    ingredient_lines: Counter[str]
    ingredient_names: frozenset[str]
    words: tuple[str, ...]
    adaptation_lines: frozenset[str]
    signature: str
    comparable: bool
    raw_by_line: dict[str, str] = field(default_factory=dict)
    # Content with explicit adaptation lines removed, to compare the base recipe.
    core_lines: Counter[str] = field(default_factory=Counter)
    core_words: tuple[str, ...] = ()
    # Ingredient lines (in order) then instructions, as one word sequence;
    # used to spot copies that differ only by spelling.
    body_words: tuple[str, ...] = ()


def _ingredient_counter(raw_lines: list[str]) -> tuple[Counter[str], dict[str, str]]:
    lines: Counter[str] = Counter()
    raw_by_line: dict[str, str] = {}
    for raw in raw_lines:
        norm = normalize_ingredient_line(raw)
        if norm:
            lines[norm] += 1
            raw_by_line.setdefault(norm, raw)
    return lines, raw_by_line


def recipe_features(index: int, recipe: dict) -> Features:
    raw_ingredients = [ing["raw_text"] for ing in recipe["ingredients"]]
    lines, raw_by_line = _ingredient_counter(raw_ingredients)
    names = frozenset(n for n in (ingredient_name(r) for r in raw_ingredients) if n)
    words = instruction_words(recipe["instructions"])
    adapt_raw = {line for _, line in find_adaptations(raw_ingredients + recipe["instructions"])}
    adaptation_lines = frozenset(" ".join(_tokens(line)) for line in adapt_raw)
    core_lines, _ = _ingredient_counter([r for r in raw_ingredients if r.strip() not in adapt_raw])
    core_words = instruction_words(
        [s for s in recipe["instructions"] if s.strip() not in adapt_raw]
    )
    signature = json.dumps(
        [sorted(lines.elements()), list(words), recipe.get("servings")], ensure_ascii=False
    )
    # Too little content to tell recipes apart: never merged, never paired.
    comparable = sum(lines.values()) >= 2 or (bool(lines) and len(words) >= 5)
    body_words = tuple(
        word for raw in raw_ingredients for word in normalize_ingredient_line(raw).split()
    ) + tuple(words)
    return Features(
        index=index,
        title_key=normalize_title(recipe["title"]),
        stem_key=normalize_file_stem(recipe["source"]["file_path"]),
        servings=recipe.get("servings"),
        ingredient_lines=lines,
        ingredient_names=names,
        words=words,
        adaptation_lines=adaptation_lines,
        signature=signature,
        comparable=comparable,
        raw_by_line=raw_by_line,
        core_lines=core_lines,
        core_words=core_words,
        body_words=body_words,
    )


# -------------------------
# Spelling
# -------------------------


@cache
def _spell_checker() -> SpellChecker:
    return SpellChecker()


def is_known_word(word: str) -> bool:
    """True if `word` is in the English dictionary (case-insensitive)."""
    return bool(_spell_checker().known([word]))


def spelling_fixes(a: Features, b: Features) -> tuple[int, list[tuple[str, str]]] | None:
    """
    If the two copies are word-for-word the same except that one of them
    misspells some words, return (index of the correctly spelled copy,
    [(misspelled, correct), ...]). Otherwise None.

    A difference counts as a spelling fix only when the two words look alike
    and exactly one is a dictionary word ("togwther" vs "together"). Two real
    words ("will" vs "with") can't be judged without reading the sentence, so
    such pairs stay in review, as do pairs where each copy has its own typos.
    """
    if a.servings != b.servings:
        return None
    titles = (a.title_key.split(), b.title_key.split()) if a.title_key and b.title_key else ([], [])
    words_a = (*titles[0], *a.body_words)
    words_b = (*titles[1], *b.body_words)
    if words_a == words_b:
        return None

    fixes: list[tuple[str, str]] = []
    winners: set[int] = set()
    matcher = SequenceMatcher(None, words_a, words_b, autojunk=False)
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            continue
        if op != "replace" or i2 - i1 != j2 - j1 or i2 - i1 > MAX_SPELLING_RUN:
            return None
        for word_a, word_b in zip(words_a[i1:i2], words_b[j1:j2], strict=True):
            if word_a == word_b:
                continue
            if any(c.isdigit() for c in word_a + word_b):
                return None  # amounts are not spelling
            if SequenceMatcher(None, word_a, word_b).ratio() < SPELLING_SIMILARITY:
                return None
            known_a, known_b = is_known_word(word_a), is_known_word(word_b)
            if known_a == known_b:
                return None
            winners.add(a.index if known_a else b.index)
            fixes.append((word_b, word_a) if known_a else (word_a, word_b))
    if len(winners) != 1:
        return None
    return winners.pop(), fixes


# -------------------------
# Pair comparison
# -------------------------


def _jaccard(a: frozenset[str] | set[str], b: frozenset[str] | set[str]) -> float:
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


def _overlap_coefficient(a: frozenset[str], b: frozenset[str]) -> float:
    """Shared items as a share of the smaller set (1.0 when one contains the other)."""
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def _counter_jaccard(a: Counter[str], b: Counter[str]) -> float:
    union = sum((a | b).values())
    return sum((a & b).values()) / union if union else 1.0


def _word_match(a: tuple[str, ...], b: tuple[str, ...]) -> tuple[float, int]:
    """(similarity ratio, number of words of `a` found in order in `b`)."""
    if not a and not b:
        return 1.0, 0
    matcher = SequenceMatcher(None, a, b, autojunk=False)
    matched = sum(block.size for block in matcher.get_matching_blocks())
    return matcher.ratio(), matched


def contains(base: Features, rich: Features) -> bool:
    """
    True when `rich` has everything `base` has -- every ingredient line, every
    instruction word in order, the same servings -- plus something more.
    """
    if base.ingredient_lines - rich.ingredient_lines:
        return False
    if base.servings is not None and base.servings != rich.servings:
        return False
    _, matched = _word_match(base.words, rich.words)
    if matched != len(base.words):
        return False
    return sum(rich.ingredient_lines.values()) > sum(base.ingredient_lines.values()) or len(
        rich.words
    ) > len(base.words)


def _titles_compatible(a: Features, b: Features) -> bool:
    return not a.title_key or not b.title_key or a.title_key == b.title_key


def _without_adaptations(f: Features) -> Features:
    return Features(
        index=f.index,
        title_key=f.title_key,
        stem_key=f.stem_key,
        servings=f.servings,
        ingredient_lines=f.core_lines,
        ingredient_names=f.ingredient_names,
        words=f.core_words,
        adaptation_lines=frozenset(),
        signature="",
        comparable=f.comparable,
    )


@dataclass
class PairResult:
    category: str
    reason: str
    canonical: int | None = None  # RICHER/SPELLING: index of the copy to keep
    near_identical: bool = False
    spelling_fixes: list[tuple[str, str]] = field(default_factory=list)  # (wrong, right)
    line_jaccard: float = 0.0
    name_jaccard: float = 0.0
    instruction_ratio: float = 0.0
    only_in_a: list[str] = field(default_factory=list)
    only_in_b: list[str] = field(default_factory=list)


def classify_pair(a: Features, b: Features) -> PairResult:
    """Classify two candidate recipes (already known not to be exact duplicates)."""
    line_j = _counter_jaccard(a.ingredient_lines, b.ingredient_lines)
    name_j = _jaccard(a.ingredient_names, b.ingredient_names)
    ratio, _ = _word_match(a.words, b.words)
    result = PairResult(
        category=AMBIGUOUS,
        reason="",
        line_jaccard=round(line_j, 3),
        name_jaccard=round(name_j, 3),
        instruction_ratio=round(ratio, 3),
        only_in_a=sorted(
            a.raw_by_line.get(x, x) for x in (a.ingredient_lines - b.ingredient_lines)
        ),
        only_in_b=sorted(
            b.raw_by_line.get(x, x) for x in (b.ingredient_lines - a.ingredient_lines)
        ),
    )
    near = line_j >= NEAR_LINE_JACCARD and (
        ratio >= NEAR_INSTRUCTION_RATIO or (not a.words and not b.words)
    )
    titles_ok = _titles_compatible(a, b)

    # Dietary adaptation: the copies differ in an explicit adaptation note,
    # and are otherwise the same recipe.
    if a.adaptation_lines != b.adaptation_lines and titles_ok:
        core_a, core_b = _without_adaptations(a), _without_adaptations(b)
        core_ratio, _ = _word_match(core_a.words, core_b.words)
        core_same = (
            core_a.ingredient_lines == core_b.ingredient_lines and core_a.words == core_b.words
        )
        if (
            core_same
            or contains(core_a, core_b)
            or contains(core_b, core_a)
            or (
                _counter_jaccard(core_a.ingredient_lines, core_b.ingredient_lines)
                >= NEAR_LINE_JACCARD
                and core_ratio >= NEAR_INSTRUCTION_RATIO
            )
        ):
            result.category = ADAPTATION
            result.reason = "same recipe; one copy documents a dietary adaptation the other lacks"
            return result

    spelling = spelling_fixes(a, b)
    if spelling is not None:
        result.category = SPELLING
        result.canonical, result.spelling_fixes = spelling
        result.near_identical = True
        result.reason = "same recipe; one copy has spelling mistakes the other doesn't"
        return result

    if titles_ok and (contains(a, b) or contains(b, a)):
        if ratio < SAME_METHOD_RATIO:
            # So much extra text usually means another recipe ran into this
            # block, not that the copy was improved.
            result.reason = "one copy contains the other plus much more (possibly merged recipes)"
            return result
        rich = b if contains(a, b) else a
        result.category = RICHER
        result.canonical = rich.index
        result.reason = "one copy has everything the other has, plus additions"
        return result

    # Materially different needs evidence from both ingredients and method.
    # Overlap is measured against the smaller ingredient list, so a copy padded
    # with parsing debris (method text or the next recipe in the ingredient
    # list) doesn't look different; a missing method is no evidence at all.
    # Several identical ingredient lines (quantities included) mean related
    # copies, whatever else differs -- review, don't call them different.
    both_have_method = len(a.words) >= MIN_METHOD_WORDS and len(b.words) >= MIN_METHOD_WORDS
    shared_lines = sum((a.ingredient_lines & b.ingredient_lines).values())
    if (
        a.title_key
        and a.title_key == b.title_key
        and both_have_method
        and shared_lines < RELATED_SHARED_LINES
    ):
        name_overlap = _overlap_coefficient(a.ingredient_names, b.ingredient_names)
        if name_overlap < DIFFERENT_NAME_OVERLAP and ratio < SAME_METHOD_RATIO:
            result.category = DIFFERENT
            result.reason = "same name, different ingredients and preparation method"
            return result
        if ratio < DIFFERENT_METHOD_RATIO and name_overlap < SAME_INGREDIENTS_OVERLAP:
            result.category = DIFFERENT
            result.reason = "same name, different preparation method"
            return result

    result.near_identical = near
    if near:
        result.reason = "almost identical, but differs in wording, amounts or parsing"
    elif not titles_ok:
        result.reason = "different titles but strongly overlapping ingredients"
    else:
        result.reason = "related copies with conflicting or unclear differences"
    return result


# -------------------------
# Candidates
# -------------------------


def find_candidate_pairs(features: list[Features]) -> set[tuple[int, int]]:
    """Index pairs worth comparing. Titles and filenames only nominate; content decides."""
    pairs: set[tuple[int, int]] = set()

    def add_group(members: list[int]) -> None:
        for i, j in combinations(sorted(members), 2):
            pairs.add((i, j))

    by_title: dict[str, list[int]] = defaultdict(list)
    by_stem: dict[str, list[int]] = defaultdict(list)
    per_file: Counter[str] = Counter(f.stem_key for f in features)
    for f in features:
        if f.title_key:
            by_title[f.title_key].append(f.index)
        # Filenames only identify a recipe when the file holds just one.
        if f.stem_key and per_file[f.stem_key] == 1:
            by_stem[f.stem_key].append(f.index)
    for members in list(by_title.values()) + list(by_stem.values()):
        add_group(members)

    # Different titles: nominate only on strong overlap of exact ingredient lines.
    by_line: dict[str, list[int]] = defaultdict(list)
    for f in features:
        for line in f.ingredient_lines:
            by_line[line].append(f.index)
    shared: Counter[tuple[int, int]] = Counter()
    for members in by_line.values():
        for i, j in combinations(sorted(members), 2):
            shared[(i, j)] += 1
    lookup = {f.index: f for f in features}
    for (i, j), n_shared in shared.items():
        a, b = lookup[i], lookup[j]
        if min(sum(a.ingredient_lines.values()), sum(b.ingredient_lines.values())) < 3:
            continue
        if n_shared >= 3 and _counter_jaccard(a.ingredient_lines, b.ingredient_lines) >= (
            CANDIDATE_LINE_JACCARD
        ):
            pairs.add((i, j))
    return pairs


# -------------------------
# Analysis
# -------------------------


@dataclass
class Analysis:
    recipes: list[dict]
    features: list[Features]
    exact_groups: list[list[int]]  # every group of 2+ identical copies
    representative: dict[int, int]  # recipe index -> its exact group's first member
    pairs: list[tuple[int, int, PairResult]]
    clusters: list[list[int]]  # representatives merged as richer copies
    cluster_canonical: dict[int, int]  # cluster's first rep -> canonical rep
    review_clusters: list[list[int]]  # richer links that could not be merged safely
    resolved: list[ResolvedDecision] = field(default_factory=list)
    decision_problems: list[str] = field(default_factory=list)

    def decision_for_pair(self, i: int, j: int) -> str | None:
        """Name of the review decision covering both recipes of a pair, if any."""
        for d in self.resolved:
            if i in d.reps.values() and j in d.reps.values():
                return d.name
        return None

    @property
    def ignored(self) -> set[int]:
        return {rep for d in self.resolved if d.ignore for rep in d.reps.values()}


# -------------------------
# Review decisions
# -------------------------
#
# A decisions file records what the user decided for recipes in the review
# list, so later runs apply it. JSON:
#   {"decisions": [{
#       "name": "Coffee Cake",
#       "versions": {"A": {"file": "Recipe Book 3/recipes201711.txt",
#                          "title": "Coffee Cake"}, ...},
#       "keep": "A",              # merge all versions into A; or "latest_file"
#       "ignore": true,           # or: leave all versions out of the collection
#       "separate": true,         # or: keep the versions apart, never merge
#       "edits": {"B": {"title": "Aloo Gobi 2", "meal_type_like": "A"}},
#       "note": "free text"
#   }]}
# "file" is relative to the recipe folder; "title" is the recipe's title as
# parsed (case-insensitive).


@dataclass
class ResolvedDecision:
    name: str
    reps: dict[str, int]  # version label -> representative recipe index
    keep: int | None = None  # representative to keep, merging the others into it
    ignore: bool = False
    separate: bool = False
    edits: dict[int, dict] = field(default_factory=dict)  # rep -> {"title", "meal_type"}


def load_decisions(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return json.load(f).get("decisions", [])


def _file_matches(file_path: str, relative: str) -> bool:
    actual = file_path.replace("\\", "/").casefold()
    wanted = relative.replace("\\", "/").strip("/").casefold()
    return actual == wanted or actual.endswith("/" + wanted)


def resolve_decisions(
    decisions: list[dict], recipes: list[dict], representative: dict[int, int]
) -> tuple[list[ResolvedDecision], list[str]]:
    """Match each decision's versions to parsed recipes; report what can't be matched."""
    resolved, problems = [], []
    for d in decisions:
        name = d.get("name", "?")
        reps: dict[str, int] = {}
        for label, version in d.get("versions", {}).items():
            title = version.get("title", "").strip().casefold()
            match = next(
                (
                    i
                    for i, r in enumerate(recipes)
                    if _file_matches(r["source"]["file_path"], version.get("file", ""))
                    and r["title"].strip().casefold() == title
                ),
                None,
            )
            if match is None:
                problems.append(f"{name}: version {label} not found ({version})")
            else:
                reps[label] = representative.get(match, match)
        if len(reps) != len(d.get("versions", {})):
            continue  # don't half-apply a decision

        rd = ResolvedDecision(
            name=name,
            reps=reps,
            ignore=bool(d.get("ignore")),
            separate=bool(d.get("separate")),
        )
        keep = d.get("keep")
        if keep == "latest_file":
            rd.keep = _latest_file_rep(reps, recipes)
        elif keep is not None:
            if keep not in reps:
                problems.append(f"{name}: keep names unknown version {keep!r}")
                continue
            rd.keep = reps[keep]
        for label, edit in d.get("edits", {}).items():
            if label not in reps:
                problems.append(f"{name}: edit names unknown version {label!r}")
                continue
            applied = {}
            if "title" in edit:
                applied["title"] = edit["title"]
            if "meal_type_like" in edit:
                applied["meal_type"] = recipes[reps[edit["meal_type_like"]]]["meal_type"]
            if "meal_type" in edit:
                applied["meal_type"] = edit["meal_type"]
            rd.edits[reps[label]] = applied
        resolved.append(rd)
    return resolved, problems


def _latest_file_rep(reps: dict[str, int], recipes: list[dict]) -> int:
    """The version whose source file was modified most recently (first on ties)."""

    def mtime(i: int) -> float:
        path = Path(recipes[i]["source"]["file_path"])
        return path.stat().st_mtime if path.exists() else float("-inf")

    return max(reps.values(), key=mtime)


def analyze(recipes: list[dict], decisions: list[dict] | None = None) -> Analysis:
    features = [recipe_features(i, r) for i, r in enumerate(recipes)]
    comparable = [f for f in features if f.comparable]

    by_signature: dict[str, list[int]] = defaultdict(list)
    for f in comparable:
        by_signature[f.signature].append(f.index)
    representative = {i: members[0] for members in by_signature.values() for i in members}
    exact_groups = [members for members in by_signature.values() if len(members) > 1]

    # Recipes too thin to compare still count as their own representative,
    # so a decision can name them (e.g. to ignore them).
    for f in features:
        representative.setdefault(f.index, f.index)
    resolved, problems = resolve_decisions(decisions or [], recipes, representative)
    ignored = {rep for d in resolved if d.ignore for rep in d.reps.values()}
    kept_apart = {
        frozenset((x, y))
        for d in resolved
        if d.separate
        for x in d.reps.values()
        for y in d.reps.values()
        if x != y
    }

    reps = [features[i] for i in sorted(set(representative.values())) if features[i].comparable]
    pairs = []
    for i, j in sorted(find_candidate_pairs(reps)):
        pairs.append((i, j, classify_pair(features[i], features[j])))

    # Union richer and spelling-variant pairs, then merge a cluster only if one
    # copy is at least as good as every other: it contains it, or it is the
    # correctly spelled version of it.
    parent = {f.index: f.index for f in reps}
    better_spelled = {
        (j if r.canonical == i else i, i if r.canonical == i else j)  # (loser, winner)
        for i, j, r in pairs
        if r.category == SPELLING
    }

    def at_least_as_good(c: int, m: int) -> bool:
        return m == c or contains(features[m], features[c]) or (m, c) in better_spelled

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, j, result in pairs:
        if i in ignored or j in ignored or frozenset((i, j)) in kept_apart:
            continue
        if result.category in (RICHER, SPELLING):
            parent[find(i)] = find(j)
    # The user's "keep" decisions merge their versions, whatever the analysis said.
    forced: set[int] = set()  # reps the user chose to keep
    for d in resolved:
        if d.keep is None or d.ignore:
            continue
        for rep in d.reps.values():
            parent.setdefault(rep, rep)
            parent[find(rep)] = find(d.keep)
        forced.add(d.keep)
    grouped: dict[int, list[int]] = defaultdict(list)
    for rep in parent:
        if rep not in ignored:
            grouped[find(rep)].append(rep)

    clusters, review_clusters, cluster_canonical = [], [], {}
    for members in grouped.values():
        if len(members) < 2:
            continue
        chosen = [m for m in members if m in forced]
        if len(chosen) > 1:
            names = sorted(d.name for d in resolved if d.keep in chosen)
            problems.append(f"conflicting keep decisions in one group: {', '.join(names)}")
            review_clusters.append(sorted(members))
            continue
        canonical = (
            chosen[0]
            if chosen
            else next(
                (c for c in members if all(at_least_as_good(c, m) for m in members)),
                None,
            )
        )
        if canonical is None:
            review_clusters.append(sorted(members))
        else:
            clusters.append(sorted(members))
            cluster_canonical[min(members)] = canonical

    return Analysis(
        recipes=recipes,
        features=features,
        exact_groups=exact_groups,
        representative=representative,
        pairs=pairs,
        clusters=clusters,
        cluster_canonical=cluster_canonical,
        review_clusters=review_clusters,
        resolved=resolved,
        decision_problems=problems,
    )


# -------------------------
# Consolidation
# -------------------------


def _source_ref(recipe: dict) -> dict:
    return {
        "file_path": recipe["source"]["file_path"],
        "file_type": recipe["source"]["file_type"],
    }


def consolidate(
    analysis: Analysis,
    nutrition_index: dict | None = None,
    hidden: frozenset[str] = frozenset(),
) -> list[dict]:
    """
    Build the consolidated local collection: one record per exact-duplicate
    group or compatible richer cluster, every other recipe unchanged. Each
    record lists all contributing source files and its explicit dietary
    adaptations (whose tags are added to `tags`, so they are searchable).
    """
    recipes, features = analysis.recipes, analysis.features
    members_of_rep: dict[int, list[int]] = defaultdict(list)
    for i, rep in analysis.representative.items():
        members_of_rep[rep].append(i)

    ignored = analysis.ignored
    edits = {rep: edit for d in analysis.resolved for rep, edit in d.edits.items()}

    # Each output record: (canonical index, contributing recipe indexes,
    # base rep or None, the representatives it covers)
    records: list[tuple[int, list[int], int | None, list[int]]] = []
    merged_reps: set[int] = set()
    for cluster in analysis.clusters:
        canonical = analysis.cluster_canonical[min(cluster)]
        indexes = sorted(i for rep in cluster for i in members_of_rep[rep])
        base = min(
            cluster,
            key=lambda r: (sum(features[r].ingredient_lines.values()), len(features[r].words)),
        )
        records.append((canonical, indexes, base, cluster))
        merged_reps.update(cluster)
    for rep, members in members_of_rep.items():
        if rep not in merged_reps and rep not in ignored:
            records.append((rep, sorted(members), None, [rep]))

    out = []
    for canonical, indexes, base, reps in sorted(records):
        recipe = copy.deepcopy(recipes[canonical])
        sources = []
        for i in indexes:
            ref = _source_ref(recipes[i])
            if ref not in sources:
                sources.append(ref)
        recipe["sources"] = sources
        recipe["title"] = recipes[best_title_index(features, [canonical, *indexes])]["title"]
        if recipe["meal_type"] in hidden:
            # The kept copy is in a staging folder (Backups, Pamphlet, ...):
            # list the recipe under the section of a copy that has one.
            recipe["meal_type"] = next(
                (recipes[i]["meal_type"] for i in indexes if recipes[i]["meal_type"] not in hidden),
                recipe["meal_type"],
            )
        for rep in reps:
            recipe.update(edits.get(rep, {}))  # the user's title / meal type changes

        # Only a richer copy has additions; a spelling fix ("coriander" for
        # "corriander") is a correction, not an added ingredient.
        if base is not None and base != canonical and contains(features[base], features[canonical]):
            _move_unclear_additions(recipe, features[canonical], features[base])

        adaptations = []
        for i in indexes:
            r = recipes[i]
            lines = [ing["raw_text"] for ing in r["ingredients"]] + r["instructions"]
            for tag, note in find_adaptations(lines):
                entry = {"tag": tag, "note": note, "source_file": r["source"]["file_path"]}
                if not any(a["tag"] == tag and a["note"] == note for a in adaptations):
                    adaptations.append(entry)
        if adaptations:
            recipe["adaptations"] = adaptations
            for a in adaptations:
                if a["tag"] not in recipe["tags"]:
                    recipe["tags"].append(a["tag"])

        # Nutrition the recipe states itself is trusted as given (the kept copy's,
        # else another copy's); otherwise it is calculated after merging and
        # edits, so it reflects the final ingredient list.
        stated = next(
            (
                recipes[i]["nutrition"]
                for i in [canonical, *indexes]
                if (recipes[i].get("nutrition") or {}).get("status") == "stated"
            ),
            None,
        )
        if stated is not None:
            recipe["nutrition"] = copy.deepcopy(stated)
        elif nutrition_index is not None:
            recipe["nutrition"] = calculate_recipe_nutrition(recipe, nutrition_index)
        out.append(recipe)

    number_same_name_recipes(out, hidden)
    for recipe in out:
        recipe["content_hash"] = compute_content_hash(recipe)
        recipe["id"] = generate_id(recipe["title"])
    return out


def dish_key(title: str) -> str:
    """
    The dish a title names, for telling same-name recipes apart: case and
    a parenthetical ignored, so "Kitchiri (Lentil Stew)" names the same dish
    as "Kitchiri".
    """
    without = re.sub(r"\([^)]*\)", " ", title)
    return " ".join(without.casefold().split())


def number_same_name_recipes(recipes: list[dict], hidden: frozenset[str] = frozenset()) -> None:
    """
    Give recipes in one section that are still separate but name the same
    dish a number: "Kitchiri", "Kitchiri 2", "Kitchiri (Lentil Stew) 3".
    Numbers follow the source file path (then the order recipes were read),
    not the recipe's size, so editing a recipe never swaps the names and a
    menu that names "Tortilla Soup" keeps getting the same recipe. Recipes in
    hidden sections don't take part -- the app doesn't list them.
    """
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for recipe in recipes:
        if recipe["meal_type"] not in hidden:
            groups[(recipe["meal_type"], dish_key(recipe["title"]))].append(recipe)
    taken = set(groups)  # an existing "Aloo Gobi 2" keeps its number
    for (section, _), members in list(groups.items()):
        if len(members) < 2:
            continue
        members.sort(key=lambda r: str(r.get("source", {}).get("file_path", "")).casefold())
        number = 1
        for recipe in members[1:]:
            number += 1
            while (section, dish_key(f"{recipe['title']} {number}")) in taken:
                number += 1
            recipe["title"] = f"{recipe['title']} {number}"
            taken.add((section, dish_key(recipe["title"])))


def _misspelled_count(title_key: str) -> int:
    return sum(1 for w in title_key.split() if len(w) >= 3 and w.isalpha() and not is_known_word(w))


def best_title_index(features: list[Features], indexes: list[int]) -> int:
    """
    Copy whose title to use: a real recipe name (not a section label like
    '---'), with the fewest misspelled words; ties go to the earliest index
    given (callers put the canonical copy first).
    """
    named = [i for i in indexes if features[i].title_key]
    if not named:
        return indexes[0]
    return min(named, key=lambda i: _misspelled_count(features[i].title_key))


def _move_unclear_additions(recipe: dict, rich: Features, base: Features) -> None:
    """
    Ingredients the richer copy adds that the source doesn't mark as optional
    become a labeled variation, so the base ingredient list isn't silently changed.
    """
    added = rich.ingredient_lines - base.ingredient_lines
    kept, moved = [], []
    for ing in recipe["ingredients"]:
        norm = normalize_ingredient_line(ing["raw_text"])
        if added[norm] > 0 and not _OPTIONAL_RE.search(ing["raw_text"]):
            added[norm] -= 1
            moved.append(ing["raw_text"])
        else:
            kept.append(ing)
    if moved:
        recipe["ingredients"] = kept
        source_file = recipe["source"]["file_path"]
        recipe["variations"] = [
            {
                "label": f"Additions in {Path(source_file).name}",
                "source_file": source_file,
                "ingredients": moved,
            }
        ]


# -------------------------
# Reporting
# -------------------------


def summarize(analysis: Analysis, files_read: int, read_failures: list[dict]) -> dict:
    counts: Counter[str] = Counter(result.category for _, _, result in analysis.pairs)
    near = sum(1 for _, _, r in analysis.pairs if r.category == AMBIGUOUS and r.near_identical)
    comparable = sum(1 for f in analysis.features if f.comparable)
    return {
        "files_read": files_read,
        "files_unreadable": len(read_failures),
        "recipes_parsed": len(analysis.recipes),
        "recipes_not_comparable": len(analysis.recipes) - comparable,
        "exact_duplicate_groups": len(analysis.exact_groups),
        "exact_duplicate_extra_copies": sum(len(g) - 1 for g in analysis.exact_groups),
        "distinct_recipes_compared": len(
            {rep for rep in analysis.representative.values() if analysis.features[rep].comparable}
        ),
        "candidate_pairs": len(analysis.pairs),
        "compatible_richer_pairs": counts[RICHER],
        "compatible_richer_clusters_merged": len(analysis.clusters),
        "compatible_richer_clusters_sent_to_review": len(analysis.review_clusters),
        "spelling_variant_pairs": counts[SPELLING],
        "dietary_adaptation_pairs": counts[ADAPTATION],
        "materially_different_same_name_pairs": counts[DIFFERENT],
        "ambiguous_pairs": counts[AMBIGUOUS],
        "ambiguous_pairs_almost_identical": near,
        "review_decisions_applied": len(analysis.resolved),
        "review_decision_problems": len(analysis.decision_problems),
    }


def _describe(recipe: dict) -> dict:
    return {"title": recipe["title"], "file": recipe["source"]["file_path"]}


def _best_title(analysis: Analysis, indexes: list[int]) -> str:
    """Best-spelled real recipe name among the copies (see best_title_index)."""
    return analysis.recipes[best_title_index(analysis.features, indexes)]["title"]


def build_report(analysis: Analysis, files_read: int, read_failures: list[dict]) -> dict:
    recipes = analysis.recipes
    return {
        "summary": summarize(analysis, files_read, read_failures),
        "exact_duplicate_groups": [
            {
                "title": _best_title(analysis, g),
                "files": [recipes[i]["source"]["file_path"] for i in g],
            }
            for g in analysis.exact_groups
        ],
        "pairs": [
            {
                "category": r.category,
                "almost_identical": r.near_identical,
                "reason": r.reason,
                "a": _describe(recipes[i]),
                "b": _describe(recipes[j]),
                "canonical": None if r.canonical is None else _describe(recipes[r.canonical]),
                "ingredient_line_overlap": r.line_jaccard,
                "ingredient_name_overlap": r.name_jaccard,
                "instruction_similarity": r.instruction_ratio,
                "ingredients_only_in_a": r.only_in_a,
                "ingredients_only_in_b": r.only_in_b,
                "spelling_fixes": [list(fix) for fix in r.spelling_fixes],
                "decided": analysis.decision_for_pair(i, j),
            }
            for i, j, r in analysis.pairs
        ],
        "decision_problems": analysis.decision_problems,
        "richer_clusters_sent_to_review": [
            [_describe(recipes[i]) for i in cluster] for cluster in analysis.review_clusters
        ],
        "unreadable_files": read_failures,
    }


_SECTION_TITLES = {
    RICHER: "Compatible richer copies (merged)",
    SPELLING: "Spelling variants (merged, correctly spelled copy kept)",
    ADAPTATION: "Dietary adaptations (kept separate, review)",
    DIFFERENT: "Materially different same-name recipes (kept separate)",
    AMBIGUOUS: "Ambiguous pairs (kept separate, review)",
}


def report_markdown(report: dict) -> str:
    s = report["summary"]
    out = [
        "# Local recipe deduplication report",
        "",
        "Policy: `docs/LOCAL_RECIPE_FILE_DEDUPLICATION_POLICY.md`. Source files were only read.",
        "",
        "| Measure | Count |",
        "|---|---|",
    ]
    out += [f"| {k.replace('_', ' ')} | {v} |" for k, v in s.items()]
    out += ["", "## Exact duplicates (merged)", ""]
    for g in report["exact_duplicate_groups"]:
        out.append(f"- **{g['title']}** — {len(g['files'])} copies")
        out += [f"  - `{p}`" for p in g["files"]]
    for category, heading in _SECTION_TITLES.items():
        out += ["", f"## {heading}", ""]
        for p in report["pairs"]:
            if p["category"] != category:
                continue
            flag = " (almost identical)" if p["almost_identical"] else ""
            if p["decided"]:
                flag += f" — decided: see '{p['decided']}'"
            out.append(f"- **{p['a']['title']}** ↔ **{p['b']['title']}**{flag} — {p['reason']}")
            out.append(f"  - A: `{p['a']['file']}`")
            out.append(f"  - B: `{p['b']['file']}`")
            if p["spelling_fixes"]:
                kept = "A" if p["canonical"] == p["a"] else "B"
                fixes = ", ".join(f"{wrong} → {right}" for wrong, right in p["spelling_fixes"])
                out.append(f"  - keeps {kept}; corrects: {fixes}")
            out.append(
                f"  - overlap: lines {p['ingredient_line_overlap']}, names "
                f"{p['ingredient_name_overlap']}, instructions {p['instruction_similarity']}"
            )
            if p["ingredients_only_in_a"]:
                out.append(f"  - only in A: {'; '.join(p['ingredients_only_in_a'])}")
            if p["ingredients_only_in_b"]:
                out.append(f"  - only in B: {'; '.join(p['ingredients_only_in_b'])}")
    if report["richer_clusters_sent_to_review"]:
        out += ["", "## Richer-copy groups sent to review (no copy contains all others)", ""]
        for cluster in report["richer_clusters_sent_to_review"]:
            out.append("- " + "; ".join(f"{d['title']} (`{d['file']}`)" for d in cluster))
    if report["decision_problems"]:
        out += ["", "## Review decisions that could not be applied", ""]
        out += [f"- {problem}" for problem in report["decision_problems"]]
    if report["unreadable_files"]:
        out += ["", "## Unreadable files", ""]
        out += [f"- `{f['file']}` — {f['error']}" for f in report["unreadable_files"]]
    return "\n".join(out) + "\n"


_REVIEW_SECTIONS = {
    1: (
        "Almost identical — quick decisions",
        "Same recipe with small differences (an amount, a word, a parsing slip). "
        "Usually: pick the right version.",
    ),
    2: (
        "Versions of the same recipe — compare",
        "Related copies whose ingredients or method conflict. Decide: one recipe "
        "(which version?), or keep them as separate variations.",
    ),
    3: (
        "Same name, probably different recipes — confirm",
        "The tool kept these separate. Just confirm they really are different dishes.",
    ),
}


def review_list_markdown(report: dict, recipe_dir: Path | None = None) -> str:
    """
    The pairs still needing a human decision, grouped so each recipe appears
    once with all its versions. Recipes already covered by a review decision
    are left out.
    """
    prefix = str(recipe_dir.resolve()) + "\\" if recipe_dir else ""
    pairs = [
        p for p in report["pairs"] if p["category"] in (AMBIGUOUS, DIFFERENT) and not p["decided"]
    ]

    def key(d: dict) -> tuple[str, str]:
        return (d["title"], d["file"])

    parent: dict[tuple[str, str], tuple[str, str]] = {}

    def find(x: tuple[str, str]) -> tuple[str, str]:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for p in pairs:
        parent[find(key(p["a"]))] = find(key(p["b"]))
    families: dict[tuple[str, str], dict] = defaultdict(lambda: {"versions": [], "pairs": []})
    for p in pairs:
        fam = families[find(key(p["a"]))]
        fam["pairs"].append(p)
        for side in ("a", "b"):
            if key(p[side]) not in fam["versions"]:
                fam["versions"].append(key(p[side]))

    def section(fam: dict) -> int:
        if {p["category"] for p in fam["pairs"]} == {DIFFERENT}:
            return 3
        return 1 if all(p["almost_identical"] for p in fam["pairs"]) else 2

    def name(fam: dict) -> str:
        titles = Counter(t for t, _ in fam["versions"])
        return min(titles, key=lambda t: (-titles[t], len(t)))

    def trim(items: list[str], n: int = 6) -> str:
        items = [i.strip() for i in items if i.strip()]
        extra = f" … (+{len(items) - n} more)" if len(items) > n else ""
        return "; ".join(items[:n]) + extra

    ordered = sorted(families.values(), key=lambda f: (section(f), name(f).lower()))
    counts = Counter(section(f) for f in ordered)
    out = [
        "# Recipes to review",
        "",
        f"{len(ordered)} recipes ({len(pairs)} flagged pairs), grouped so each recipe appears "
        "once. Recipes you have already decided (decisions file) are not listed. "
        "Write your decision in the box.",
        "",
        "Overlap: **ingredients** = share of identical ingredient lines, "
        "**method** = how similar the instructions read (100% = same wording).",
        "",
    ]
    out += [f"- {_REVIEW_SECTIONS[s][0]}: {counts[s]}" for s in (1, 2, 3)]
    number = 0
    for s in (1, 2, 3):
        heading, blurb = _REVIEW_SECTIONS[s]
        out += ["", f"## {heading}", "", blurb, ""]
        for fam in ordered:
            if section(fam) != s:
                continue
            number += 1
            labels = {v: chr(ord("A") + i) for i, v in enumerate(fam["versions"])}
            out += [f"### {number}. {name(fam)}  ({len(fam['versions'])} versions)", ""]
            out += ["- [ ] Decision: ", ""]
            for (title, file), label in labels.items():
                out.append(f"  - **{label}** — {title} — `{file.removeprefix(prefix)}`")
            out.append("")
            for p in fam["pairs"]:
                a, b = labels[key(p["a"])], labels[key(p["b"])]
                out.append(
                    f"  - {a} vs {b}: {p['reason']} — ingredients "
                    f"{round(p['ingredient_line_overlap'] * 100)}%, method "
                    f"{round(p['instruction_similarity'] * 100)}%"
                )
                if p["ingredients_only_in_a"]:
                    out.append(f"    - only in {a}: {trim(p['ingredients_only_in_a'])}")
                if p["ingredients_only_in_b"]:
                    out.append(f"    - only in {b}: {trim(p['ingredients_only_in_b'])}")
            out.append("")
    return "\n".join(out) + "\n"


# -------------------------
# Entry points
# -------------------------


def parse_collection(
    recipe_dir: Path, supported_extensions, skip_dirs: tuple[Path, ...] = ()
) -> tuple[list[dict], int, list[dict]]:
    """Parse every supported source file under recipe_dir. Read-only."""
    recipes, failures, files_read = [], [], 0
    skip = tuple(d.resolve() for d in skip_dirs)
    for path in sorted(recipe_dir.rglob("*")):
        if not path.is_file() or not is_source_candidate(path, supported_extensions, recipe_dir):
            continue
        if any(path.resolve().is_relative_to(d) for d in skip):
            continue
        files_read += 1
        try:
            recipes.extend(recipe_ingest.parse_source_file(path))
        except Exception as e:
            failures.append({"file": str(path.resolve()), "error": str(e) or type(e).__name__})
    return recipes, files_read, failures


def assign_sections(recipes: list[dict], recipe_dir: Path, sections: SectionRules) -> None:
    """Set each recipe's section from its folders and "Category:" line (see SectionRules)."""
    root = recipe_dir.resolve()
    for recipe in recipes:
        path = Path(recipe["source"]["file_path"])
        folders = path.relative_to(root).parts[:-1] if path.is_relative_to(root) else ()
        recipe["meal_type"] = sections.section_for(folders, recipe.get("category"))


def write_consolidated(recipes: list[dict], out_dir: Path) -> None:
    """Write consolidated records to a new or empty folder, one JSON per recipe."""
    if out_dir.exists() and any(out_dir.iterdir()):
        raise FileExistsError(f"consolidated_dir must be new or empty: {out_dir}")
    for recipe in recipes:
        errors = validate_recipe(recipe)
        if errors:
            raise ValueError(f"Consolidated recipe '{recipe['title']}' is invalid: {errors}")
    for recipe in recipes:
        meal_dir = out_dir / recipe["meal_type"]
        meal_dir.mkdir(parents=True, exist_ok=True)
        with open(meal_dir / f"{recipe['id']}.json", "w", encoding="utf-8") as f:
            json.dump(recipe, f, indent=2, ensure_ascii=False)


def run(
    recipe_dir: Path,
    report_dir: Path,
    supported_extensions,
    consolidated_dir: Path | None = None,
    skip_dirs: tuple[Path, ...] = (),
    decisions_path: Path | None = None,
    nutrition_index: dict | None = None,
    sections: SectionRules | None = None,
) -> dict:
    sections = sections or SectionRules()
    recipes, files_read, failures = parse_collection(recipe_dir, supported_extensions, skip_dirs)
    assign_sections(recipes, recipe_dir, sections)
    decisions = load_decisions(decisions_path) if decisions_path else []
    analysis = analyze(recipes, decisions)
    report = build_report(analysis, files_read, failures)
    report_dir.mkdir(parents=True, exist_ok=True)
    with open(report_dir / "dedup_report.json", "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
    (report_dir / "dedup_report.md").write_text(report_markdown(report), encoding="utf-8")
    (report_dir / "review_list.md").write_text(
        review_list_markdown(report, recipe_dir), encoding="utf-8"
    )
    if consolidated_dir is not None:
        consolidated = consolidate(analysis, nutrition_index, sections.hidden)
        write_consolidated(consolidated, consolidated_dir)
        report["summary"]["recipes_after_consolidation"] = len(consolidated)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Report (and optionally consolidate) duplicate recipes in local source files."
    )
    parser.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG_PATH),
        help="YAML config (default: config/config.yaml)",
    )
    parser.add_argument("--recipe_dir", help="Override paths.recipe_dir from config")
    parser.add_argument("--report_dir", required=True, help="Where to write dedup_report.json/.md")
    parser.add_argument(
        "--consolidated_dir",
        help="Write the consolidated collection here (must be new or empty). Omit for report only.",
    )
    parser.add_argument(
        "--decisions",
        help="Review decisions JSON (default: paths.dedup_decisions from config, if it exists)",
    )
    args = parser.parse_args()

    config = load_config(args.config)
    configure_logging(config.get("logging", {}).get("level", "INFO"))
    recipe_ingest.config = config
    recipe_dir = Path(args.recipe_dir or config["paths"]["recipe_dir"])
    if not recipe_dir.exists():
        raise FileNotFoundError(f"recipe_dir does not exist: {recipe_dir}")
    extensions = set(
        config.get("processing", {}).get(
            "supported_extensions", recipe_ingest.DEFAULT_SUPPORTED_EXTENSIONS
        )
    )
    # Generated JSON may live inside the recipe folder; it is output, not a source.
    skip = tuple(Path(p) for p in [config["paths"].get("json_recipe_dir")] if p)
    decisions_file = args.decisions or config["paths"].get("dedup_decisions")
    decisions_path = Path(decisions_file) if decisions_file else None
    if decisions_path and not decisions_path.exists():
        if args.decisions:
            raise FileNotFoundError(f"decisions file does not exist: {decisions_path}")
        decisions_path = None  # the configured default just hasn't been created yet
    logger.info("Review decisions: %s", decisions_path or "none")
    # Nutrition for consolidated records, same source and cache as recipe_ingest.py.
    # Optional: without the FDC data, records keep nutrition: null.
    nutrition_index = None
    fdc_dir = config["paths"].get("nutritional_db_dir")
    cache = Path(config["paths"].get("nutrition_index_cache", "nutrition_index.json"))
    if args.consolidated_dir and (cache.exists() or (fdc_dir and Path(fdc_dir).exists())):
        nutrition_index = load_or_build_index(Path(fdc_dir) if fdc_dir else None, cache)
    logger.info(
        "Nutrition: %s",
        "calculated" if nutrition_index else "skipped (no FDC data)",
    )
    result = run(
        recipe_dir,
        Path(args.report_dir),
        extensions,
        Path(args.consolidated_dir) if args.consolidated_dir else None,
        skip_dirs=skip,
        decisions_path=decisions_path,
        nutrition_index=nutrition_index,
        sections=SectionRules.from_config(config),
    )
    for key, value in result["summary"].items():
        logger.info("%s: %s", key, value)
