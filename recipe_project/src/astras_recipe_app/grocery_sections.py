"""
Store sections for grocery lists, and the grocery name of an ingredient.

The map of ingredient words to store sections is global: the default is
config/grocery_sections.yaml, and a personal file named by
paths.grocery_sections in config.yaml can move words to other sections or add
new ones. Menus and recipes never set sections.

A grocery name is split into its base ("avocado"), which decides the section,
the sort order and which lines are added together, and descriptive words
("sliced") shown after it: "avocado, sliced".
"""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from astras_recipe_app.config_utils import CONFIG_DIR
from astras_recipe_app.ingredient_parsing import (
    COSMETIC_PREP_WORDS,
    IDENTITY_PREP_WORDS,
    singularize,
)

DEFAULT_SECTIONS_FILE = CONFIG_DIR / "grocery_sections.yaml"
OTHER = "Other"

# Words that say how an ingredient is prepared; shown, but never part of the base.
_PREP_WORDS = COSMETIC_PREP_WORDS | {
    "beaten",
    "crumbled",
    "crushed",
    "cubed",
    "drained",
    "grated",
    "halved",
    "lightly",
    "mashed",
    "packed",
    "quartered",
    "rinsed",
    "shredded",
    "sifted",
    "toasted",
}
# Words that say which product to buy: lines with and without them stay separate.
_FORM_WORDS = IDENTITY_PREP_WORDS - {"ground"} | {"canned", "frozen"}
_ADVERBS = {"coarsely", "finely", "lightly", "roughly", "thinly"}
# Leading words skipped when sorting, so the same food sorts together.
_SORT_SKIP_WORDS = {
    "concentrated",
    "extra-firm",
    "extra-virgin",
    "firm",
    "full-fat",
    "granulated",
    "instant",
    "large",
    "light",
    "low-fat",
    "medium",
    "organic",
    "plain",
    "raw",
    "ripe",
    "roasted",
    "salted",
    "small",
    "strong",
    "sugar-free",
    "sweetened",
    "unsalted",
    "unsweetened",
}
_SEPARATE_FORMS = {"canned", "dried", "frozen", "dehydrated"}
_OPTIONAL_RE = re.compile(r"\(\s*optional\s*\)|\boptional\b", re.IGNORECASE)
_PACKAGE_RE = re.compile(
    r"^\s*(\([^)]*\)\s*(?:cans?|jars?|packages?|boxes?|bags?|cartons?))\b\s*", re.IGNORECASE
)
_PAREN_RE = re.compile(r"\(([^)]*)\)")
# "salt to taste" and "pinch of salt" are salt.
_TO_TASTE_RE = re.compile(
    r"\s+(?:to\s+taste|as\s+needed|a\s+needed|(?:to|for)\s+garnish)\s*$", re.IGNORECASE
)
_SMALL_AMOUNT_RE = re.compile(
    r"^(?:small\s+|large\s+)?(?:pinch|dash|handful|squeeze)(?:\s+of)?\s+(?=\S)", re.IGNORECASE
)


class GrocerySectionsError(ValueError):
    """Invalid grocery-section file."""


@dataclass(frozen=True)
class GroceryName:
    """An ingredient as it appears on a grocery list."""

    base: str  # as written, for display: "black soybeans"
    key: str  # singular, lower case, for matching: "black soybean"
    details: tuple[str, ...]  # "canned", "rinse and drain"
    package: str | None  # "(15 ounce) can"
    optional: bool

    @property
    def form(self) -> frozenset[str]:
        """The words that make it a different product to buy (canned, frozen, dried)."""
        words = {word for detail in self.details for word in detail.casefold().split()}
        return frozenset(words & _SEPARATE_FORMS)


def grocery_name(name: str, notes: str | None = None) -> GroceryName:
    """
    Split an ingredient name (and its notes) into base and descriptive words:
    'sliced avocado (optional)' -> avocado, ('sliced',), optional.
    '(15 ounce) can black beans, rinsed and drained' -> black beans,
    ('rinsed and drained',), package '(15 ounce) can'.
    """
    optional = bool(_OPTIONAL_RE.search(name) or (notes and _OPTIONAL_RE.search(notes)))
    text = _OPTIONAL_RE.sub("", name)
    package = None
    match = _PACKAGE_RE.match(text)
    if match:
        package = " ".join(match.group(1).split())
        text = text[match.end() :]
    details: list[str] = []
    details += [part.strip() for part in _PAREN_RE.findall(text)]
    text = _PAREN_RE.sub(" ", text)
    head, _, tail = text.partition(",")
    words = head.split()
    leading: list[str] = []
    while len(words) > 1 and words[0].casefold() in _PREP_WORDS | _FORM_WORDS:
        leading.append(words.pop(0))
    details = leading + [part.strip() for part in tail.split(",")] + details
    if notes:
        details += [part.strip() for part in _OPTIONAL_RE.sub("", notes).split(",")]
    base = _SMALL_AMOUNT_RE.sub("", _TO_TASTE_RE.sub("", " ".join(words))).strip(" ;:.")
    base_words = set(base.casefold().split())
    kept: list[str] = []
    for detail in _join_adverbs(details):
        detail = " ".join(detail.split()).strip(" ;:.")
        words = set(detail.casefold().split())
        shown = {word for k in kept for word in k.casefold().split()}
        # Not already said by the base or another description ("sliced thinly", "thinly").
        if words and not words <= base_words | shown and detail.casefold() != "to taste":
            # A fuller description replaces one it contains: "finely grated" for "grated".
            kept = [k for k in kept if not set(k.casefold().split()) <= words]
            kept.append(detail)
    key = " ".join(singularize(word) for word in base.casefold().split())
    return GroceryName(base or name.strip(), key, tuple(kept), package, optional)


def _join_adverbs(details: list[str]) -> list[str]:
    """Keep 'finely' with the word after it: ['finely', 'grated'] -> ['finely grated']."""
    joined: list[str] = []
    for detail in details:
        if joined and joined[-1].strip().casefold() in _ADVERBS:
            joined[-1] = f"{joined[-1].strip()} {detail.strip()}"
        else:
            joined.append(detail)
    return joined


def sort_key(key: str) -> str:
    """The key without words like 'unsweetened', so cocoa powder sorts under C."""
    words = key.split()
    while len(words) > 1 and words[0] in _SORT_SKIP_WORDS:
        words.pop(0)
    return " ".join(words)


@dataclass(frozen=True)
class GrocerySections:
    """Store sections in list order, and the ingredient words in each."""

    order: tuple[str, ...]
    by_word: dict[str, str]

    def section_for(self, name: GroceryName) -> str:
        """
        The store section for an ingredient. A product word (canned, frozen)
        or package decides first; otherwise the longest listed word found in
        the base, so 'coconut milk' can differ from 'milk'.
        """
        for word in sorted(name.form, key=len, reverse=True):
            if word in self.by_word:
                return self.by_word[word]
        if name.package:
            for word in name.package.casefold().replace("(", " ").replace(")", " ").split():
                section = self.by_word.get(singularize(word))
                if section:
                    return section
        best = ""
        for word in self.by_word:
            if len(word) > len(best) and re.search(
                rf"(?<![\w-]){re.escape(word)}(?![\w-])", name.key
            ):
                best = word
        return self.by_word[best] if best else OTHER


def _read_sections(path: Path) -> dict[str, list[str]]:
    try:
        raw: Any = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as error:
        raise GrocerySectionsError(f"Could not read grocery sections {path}: {error}") from error
    if not isinstance(raw, dict):
        raise GrocerySectionsError(f"{path} must map store sections to lists of ingredient words")
    sections: dict[str, list[str]] = {}
    seen: dict[str, str] = {}
    for section, words in raw.items():
        if not isinstance(section, str) or not section.strip():
            raise GrocerySectionsError(f"{path}: section names must be non-empty text")
        if not isinstance(words, list) or any(
            not isinstance(w, str) or not w.strip() for w in words
        ):
            raise GrocerySectionsError(f"{path}: {section} must be a list of ingredient words")
        for word in words:
            key = " ".join(singularize(w) for w in word.casefold().split())
            if key in seen:
                raise GrocerySectionsError(
                    f"{path}: '{word}' is listed under both {seen[key]} and {section}"
                )
            seen[key] = section.strip()
        sections[section.strip()] = [w.strip() for w in words]
    return sections


def load_grocery_sections(
    personal_path: Path | str | None = None, default_path: Path = DEFAULT_SECTIONS_FILE
) -> GrocerySections:
    """The default sections, with a personal file's words moved or added on top."""
    order: list[str] = []
    by_word: dict[str, str] = {}
    for path in [default_path, *([personal_path] if personal_path else [])]:
        for section, words in _read_sections(Path(path)).items():
            if section not in order:
                order.append(section)
            for word in words:
                by_word[" ".join(singularize(w) for w in word.casefold().split())] = section
    if OTHER in order:
        order.remove(OTHER)
    return GrocerySections((*order, OTHER), by_word)
