import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from astras_recipe_app.config_utils import CONFIG_DIR, ConfigError, require_existing_files

# Folder names that don't name a section of their own.
_SECTION_ALIASES = {
    "Recipes": "Other",  # files at the top of the recipe folder
    "Vegetables": "Vegetable Sides",
}

DEFAULT_CATEGORIES_FILE = CONFIG_DIR / "categories.yaml"


def load_categories(path: Path = DEFAULT_CATEGORIES_FILE) -> list[str]:
    """The categories a recipe can be filed under, in order, from config/categories.yaml.

    The list is shared by the whole family, so it is a reviewed file beside config.yaml and
    not a personal setting.

    Raises:
        ConfigError: The file is missing or isn't a list of names.
    """
    require_existing_files(path)
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise ConfigError(f"Could not read {path}: {error}") from error
    if not isinstance(raw, list) or not all(isinstance(n, str) and n.strip() for n in raw):
        raise ConfigError(f"{path} must be a list of category names, one per line")
    return [name.strip() for name in raw]


def normalize_meal_type(name: str) -> str:
    """
    The section name shown in the app for a recipe folder name, e.g.
    "BreadsandStarches" -> "Breads and Starches", "MainDishes" -> "Main Dishes".
    Plurals are kept as the folder spells them.
    """
    name = (name or "").strip()
    if not name:
        return "Other"
    # Split run-together words: "MainDishes", "AnyMeal", and "BreadsandStarches",
    # where a lowercase "and" joins two capitalized words.
    name = re.sub(r"(?<=[a-z])and(?=[A-Z])", " and ", name)
    name = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)
    words = [w if w == "and" else w[:1].upper() + w[1:] for w in name.split()]
    name = " ".join(words)
    return _SECTION_ALIASES.get(name, name)


@dataclass(frozen=True)
class SectionRules:
    """
    How recipes get their section, from config `sections`:
    - hidden: folders the app doesn't list (their recipes still merge with
      copies elsewhere, and a merged recipe is listed under a visible copy's
      section).
    - collections: folders of recipe books and exports. A recipe anywhere
      inside one takes its section from its own "Category:" line through
      `categories`; one with no usable category stays in the collection's
      own section, which is hidden.
    - categories: "Category:" label -> section, e.g. Entree -> Main Dishes.
    """

    hidden: frozenset[str] = frozenset()
    collections: frozenset[str] = frozenset()
    categories: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_config(cls, config: dict) -> SectionRules:
        """The rules from the `sections` part of the config (hidden, collections, categories)."""
        sections = config.get("sections") or {}
        collections = frozenset(normalize_meal_type(f) for f in sections.get("collections") or [])
        hidden = frozenset(normalize_meal_type(f) for f in sections.get("hidden") or [])
        categories = {
            label.strip().casefold(): section
            for label, section in (sections.get("categories") or {}).items()
        }
        return cls(hidden | collections, collections, categories)

    def section_for(self, folders: tuple[str, ...], category: str | None) -> str:
        """
        The section for a recipe whose file sits in `folders` (relative to the
        recipe folder, outermost first) and has this "Category:" label. For
        "Lunch, Breakfast" the first label that maps to a section wins.
        """
        section = normalize_meal_type(folders[-1] if folders else "")
        if section in self.hidden and section not in self.collections:
            return section
        collection = next(
            (normalize_meal_type(f) for f in folders if normalize_meal_type(f) in self.collections),
            None,
        )
        if collection is None:
            return section
        for label in (category or "").split(","):
            mapped = self.categories.get(label.strip().casefold())
            if mapped:
                return mapped
        return collection


def hidden_sections(config: dict) -> frozenset[str]:
    """
    The section names the app doesn't list: config sections.hidden plus the
    collection folders (folder names, normalized like any folder name).
    """
    return SectionRules.from_config(config).hidden
