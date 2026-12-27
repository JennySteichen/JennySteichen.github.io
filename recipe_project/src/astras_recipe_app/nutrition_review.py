"""
Nutrition review report: what keeps recipes from having nutrition, across
the whole collection, so name matches can be reviewed and approved.

    python -m astras_recipe_app.nutrition_review [--config config.yaml] [--json_recipe_dir DIR]
        [--output FILE]

Writes `data/nutrition_review.md` (gitignored) by default:
- how many recipes have stated, calculated or unavailable nutrition;
- reviewed aliases (food_aliases.yaml) whose USDA id is wrong or missing;
- ingredient names with no exact USDA match, or an ambiguous one, with the
  closest USDA foods -- approve one by adding it to food_aliases.yaml;
- matched foods whose amount can't be converted to grams;
- the most common matches, to spot-check.

Ingredient lines are re-parsed with the current parser, so the report shows
what a fresh ingest would give. Read-only: recipe files are never changed.
"""

import argparse
import json
import logging
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from astras_recipe_app.calculate_nutrition import (
    _tokenize,
    alias_problems,
    calculate_recipe_nutrition,
    check_ingredient,
    load_configured_index,
    match_name,
)
from astras_recipe_app.config_utils import (
    DEFAULT_CONFIG_PATH,
    ConfigError,
    load_config,
    require_dir,
    require_path,
)
from astras_recipe_app.ingredient_parsing import (
    is_ingredient_debris,
    is_ingredient_heading,
    parse_ingredient_heading,
    parse_ingredient_line,
    split_ingredient_line,
)
from astras_recipe_app.logging_utils import configure_logging_from_config

logger = logging.getLogger(__name__)


# Problems that a reviewed alias can fix, as opposed to amounts.
MATCH_REASONS = {"no match", "no exact match", "ambiguous"}

EXAMPLES_KEPT = 3


@dataclass
class Problem:
    """How often one name or amount was unknown, with a few example lines."""

    count: int = 0
    examples: list = field(default_factory=list)
    reasons: Counter = field(default_factory=Counter)
    match: object = None  # the last FoodMatch, for its candidates

    def add(self, raw_text: str, reason: str | None = None, match: object = None) -> None:
        """Count one more occurrence, keeping up to EXAMPLES_KEPT distinct example lines."""
        self.count += 1
        if reason is not None:
            self.reasons[reason] += 1
        if match is not None:
            self.match = match
        if len(self.examples) < EXAMPLES_KEPT and raw_text not in self.examples:
            self.examples.append(raw_text)


def reparse_ingredients(recipe: dict) -> list[dict]:
    """The recipe's ingredient lines parsed with the current parser."""
    ingredients = []
    for ing in recipe.get("ingredients", []):
        line = ing.get("raw_text", "")
        if is_ingredient_debris(line):
            continue
        if is_ingredient_heading(line):
            ingredients.append(parse_ingredient_heading(line))
        else:
            ingredients.extend(parse_ingredient_line(part) for part in split_ingredient_line(line))
    return ingredients


def review(recipes: list[dict], index: dict) -> dict:
    """Counts and examples for the report, from the recipe dicts and the nutrition index."""
    statuses = Counter()
    names = defaultdict(Problem)
    amounts = defaultdict(Problem)
    matched = Counter()
    blocked_by_one = Counter()

    for recipe in recipes:
        stored = recipe.get("nutrition") or {}
        if stored.get("status") in ("stated", "entered"):  # a person's numbers, not ours
            statuses[stored["status"]] += 1
            continue
        ingredients = reparse_ingredients(recipe)
        if not ingredients:
            statuses["no ingredients"] += 1
            continue
        nutrition = calculate_recipe_nutrition({**recipe, "ingredients": ingredients}, index)
        statuses[nutrition["status"]] += 1

        problems = []
        for ing in ingredients:
            # "garlic" and "garlic," are one name; so are "chia seed" and "chia seeds".
            name = match_name(ing)
            key = " ".join(sorted(_tokenize(name))) or name
            check = check_ingredient(ing, index)
            if check.status == "ok" and check.food is not None and check.match is not None:
                matched[(name, check.food["description"], check.match.reason)] += 1
            if check.status != "unknown":
                continue
            problems.append(key)
            if check.reason in MATCH_REASONS:
                names[key].add(ing["raw_text"], check.reason, check.match)
            else:
                food = check.food["description"] if check.food else "?"
                amounts[(food, check.reason)].add(ing["raw_text"])
        if len(set(problems)) == 1:
            blocked_by_one[problems[0]] += 1

    return {
        "statuses": statuses,
        "names": names,
        "amounts": amounts,
        "matched": matched,
        "blocked_by_one": blocked_by_one,
        "alias_problems": alias_problems(index.get("_aliases", {}), index),
    }


def _cell(text: object) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def report_markdown(result: dict, limit: int = 150) -> str:
    """The nutrition review report as Markdown text.

    Args:
        result: The review result, with `statuses` and the problem lists.
        limit: The most problems to list in each table.
    """
    lines = ["# Nutrition review", ""]
    statuses = result["statuses"]
    lines += [
        f"Recipes: {sum(statuses.values())}. "
        + ", ".join(f"{name}: {count}" for name, count in statuses.most_common()),
        "",
        "Approve a match by adding it to `config/food_aliases.yaml` (the name, the USDA fdc_id "
        "and its description). Re-run this report to see the effect.",
        "",
    ]

    if result["alias_problems"]:
        lines += ["## Alias problems", ""]
        lines += [f"- {_cell(p)}" for p in result["alias_problems"]] + [""]

    if result["blocked_by_one"]:
        lines += [
            "## Names that alone block a recipe",
            "",
            "Recipes where this is the only unknown ingredient name: the quickest wins.",
            "",
            "| Name | Recipes |",
            "|---|---|",
        ]
        for name, count in result["blocked_by_one"].most_common(40):
            lines.append(f"| {_cell(name)} | {count} |")
        lines.append("")

    lines += [
        "## Names to review",
        "",
        "No exact USDA match, or an ambiguous one. Candidates are the closest USDA foods "
        "(fdc_id: description), best first; none was used.",
        "",
        "| Name | Lines | Why | Example | Candidates |",
        "|---|---|---|---|---|",
    ]
    ranked = sorted(result["names"].items(), key=lambda item: (-item[1].count, item[0]))
    for name, entry in ranked[:limit]:
        match = entry.match
        candidates = "; ".join(
            f"{food['fdc_id']}: {food['description']}"
            for food in (match.candidates if match else [])[:3]
        )
        lines.append(
            f"| {_cell(name)} | {entry.count} | {_cell(entry.reasons.most_common(1)[0][0])} "
            f"| {_cell(entry.examples[0])} | {_cell(candidates)} |"
        )
    if len(ranked) > limit:
        lines.append(f"\n{len(ranked) - limit} more names not shown.")
    lines.append("")

    lines += [
        "## Matched, but the amount can't be converted",
        "",
        "| USDA food | Why | Lines | Example |",
        "|---|---|---|---|",
    ]
    ranked_amounts = sorted(result["amounts"].items(), key=lambda item: -item[1].count)
    for (food, reason), entry in ranked_amounts[:limit]:
        lines.append(
            f"| {_cell(food)} | {_cell(reason)} | {entry.count} | {_cell(entry.examples[0])} |"
        )
    lines.append("")

    lines += [
        "## Most common matches (spot-check)",
        "",
        "| Name | USDA food | How | Lines |",
        "|---|---|---|---|",
    ]
    for (name, description, how), count in result["matched"].most_common(100):
        lines.append(f"| {_cell(name)} | {_cell(description)} | {how} | {count} |")
    lines.append("")
    return "\n".join(lines)


def load_recipes(json_recipe_dir: str | Path) -> list[dict]:
    """Every recipe JSON under the folder, skipping files that cannot be read."""
    recipes = []
    for path in sorted(Path(json_recipe_dir).rglob("*.json")):
        try:
            recipes.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError) as e:
            logger.warning("Skipping unreadable recipe JSON %s: %s", path, e)
    return recipes


def main(argv: list[str] | None = None) -> dict:
    """Command line: write the nutrition review report.

    Args:
        argv: Command-line arguments; None reads `sys.argv`.
    """
    parser = argparse.ArgumentParser(description="Write the nutrition review report.")
    parser.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG_PATH),
        help="YAML config (default: config/config.yaml)",
    )
    parser.add_argument("--json_recipe_dir", help="Override paths.json_recipe_dir from config")
    parser.add_argument(
        "--output", help="Report file to write (default: paths.nutrition_review_file)"
    )
    args = parser.parse_args(argv)

    config = load_config(args.config)
    configure_logging_from_config(config)
    index = load_configured_index(config)
    if index is None:
        raise ConfigError(
            "The nutrition review needs a nutrition index: set paths.nutritional_db_dir and "
            "paths.nutrition_index_cache in config.yaml"
        )
    recipes = load_recipes(require_dir(config, "json_recipe_dir", args.json_recipe_dir))
    result = review(recipes, index)

    output = require_path(config, "nutrition_review_file", args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(report_markdown(result), encoding="utf-8")
    logger.info("Nutrition review written: %s", output)
    for name, count in result["statuses"].most_common():
        logger.info("%s: %s", name, count)
    return result


if __name__ == "__main__":
    main()
