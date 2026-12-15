"""Export an externally selected menu and its recipes as an ODT meal plan."""

import argparse
import logging
import re
from datetime import date
from pathlib import Path
from typing import Any

from astras_recipe_app.config_utils import (
    DEFAULT_CONFIG_PATH,
    ConfigError,
    load_config,
    require_dir,
)
from astras_recipe_app.formatting_utils import hidden_sections
from astras_recipe_app.grocery_sections import OTHER, GrocerySectionsError, load_grocery_sections
from astras_recipe_app.logging_utils import configure_logging
from astras_recipe_app.meal_plan import (
    MealPlanError,
    MenuManifest,
    aggregate_groceries,
    load_manifest,
    load_recipes_by_title,
    recipe_as_written,
    scale_recipe,
    validate_manifest,
)
from astras_recipe_app.render_meal_plan_odt import render_meal_plan_odt

logger = logging.getLogger(__name__)
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def main(argv: list[str] | None = None) -> int:
    """Export a menu manifest or a single recipe to a scaled ODT document.

    Args:
        argv: Command-line arguments; None reads `sys.argv`.

    Returns:
        The exit code: 0 on success.
    """
    parser = argparse.ArgumentParser(
        description=(
            "Export a selected menu manifest, or one recipe, to a scaled ODT document "
            "with its grocery list."
        )
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--manifest",
        type=Path,
        help="JSON file describing the already selected menu, recipes, and prep notes",
    )
    source.add_argument(
        "--recipe",
        help='One recipe by title ("Title" or "Title [Section]"): the recipe, then its '
        "grocery list, with no menu page",
    )
    parser.add_argument(
        "--servings",
        type=int,
        help="With --recipe: servings to scale to (default: the recipe's own servings)",
    )
    parser.add_argument(
        "--recipe-yield",
        type=float,
        help="With --recipe: servings the recipe makes, when it doesn't say",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help="Project YAML configuration (default: config/config.yaml)",
    )
    parser.add_argument(
        "--recipe-json-dir",
        type=Path,
        help="Override the recipe JSON directory from the project configuration",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Output ODT path (default: data/meal_plans/YYYYMMDDMealPlan.odt)",
    )
    args = parser.parse_args(argv)
    if args.manifest and (args.servings is not None or args.recipe_yield is not None):
        parser.error("--servings and --recipe-yield go with --recipe; a manifest sets its own")

    try:
        config = load_config(args.config)
        configure_logging(config.get("logging", {}).get("level", "INFO"))
        recipe_dir = require_dir(config, "json_recipe_dir", args.recipe_json_dir)
        if args.recipe:
            manifest, selected, warnings, as_written = _single_recipe(
                args.recipe, args.servings, args.recipe_yield, recipe_dir, config
            )
        else:
            manifest = load_manifest(args.manifest)
            # Recipes you already have get no page and add nothing to the grocery list.
            selected, warnings = load_recipes_by_title(
                recipe_dir, manifest.printed_recipes, hidden_sections(config)
            )
            as_written = False
        for warning in [*manifest.warnings, *warnings]:
            logger.warning(warning)
        scaled = [
            recipe_as_written(selected[entry])
            if as_written
            else scale_recipe(
                selected[entry],
                manifest.target_servings,
                manifest.serving_overrides.get(entry),
                manifest.yield_override_notes.get(entry),
            )
            for entry in manifest.printed_recipes
        ]
        # Links inside the document go to the recipe's id, its bookmark name.
        recipe_links = {
            label: str(selected[entry]["id"])
            for label, entry in manifest.recipe_links.items()
            if entry in selected
        }
        groceries = aggregate_groceries(
            scaled,
            load_grocery_sections(config["paths"].get("grocery_sections")),
            manifest.menu_groceries,
            manifest.target_servings,
        )
        unsorted = sorted({item.name for item in groceries if item.category == OTHER})
        if unsorted:
            logger.warning(
                "No store section for: %s. Add them to config/grocery_sections.yaml "
                "(or your own file, set as paths.grocery_sections in config.yaml).",
                ", ".join(unsorted),
            )
        printed_date = date.today()
        if args.recipe:
            title = str(selected[manifest.recipes[0]].get("title", "Recipe"))
            name = re.sub(r"[^0-9A-Za-z]+", "", title.title()) or "Recipe"
        else:
            name = "MealPlan"
        output_path = args.output or (
            PROJECT_ROOT / "data" / "meal_plans" / f"{printed_date.strftime('%Y%m%d')}{name}.odt"
        )
        if output_path.exists():
            raise MealPlanError(
                f"Output already exists: {output_path}. Choose another path with --output."
            )
        render_meal_plan_odt(
            manifest, scaled, groceries, printed_date, output_path, recipe_links=recipe_links
        )
    except (ConfigError, GrocerySectionsError, MealPlanError, OSError) as error:
        parser.error(str(error))

    logger.info("Created meal plan: %s", output_path)
    return 0


def _single_recipe(
    entry: str,
    servings: int | None,
    recipe_yield: float | None,
    recipe_dir: Path,
    config: dict[str, Any],
) -> tuple[MenuManifest, dict[str, dict[str, Any]], list[str], bool]:
    """
    A one-line menu for one recipe, the recipe found by title, warnings, and
    whether to print it as written (it gives no servings and none were asked for).
    """
    selected, warnings = load_recipes_by_title(recipe_dir, [entry], hidden_sections(config))
    recipe = selected[entry]
    own = recipe.get("servings")
    own_servings = (
        own if isinstance(own, (int, float)) and not isinstance(own, bool) and own > 0 else None
    )
    as_written = servings is None and recipe_yield is None and own_servings is None
    if servings is None:
        servings = round(recipe_yield or own_servings or 1)
    if servings <= 0:
        raise MealPlanError("--servings must be a positive whole number")
    if own_servings is None and recipe_yield is None and not as_written:
        raise MealPlanError(
            f"{recipe.get('title', entry)} doesn't say how many servings it makes; "
            "add --recipe-yield N to scale it"
        )
    raw: dict[str, Any] = {
        "target_servings": servings,
        "menu": {"Recipe": [entry]},
        "recipes": [entry],
    }
    if recipe_yield is not None:
        raw["serving_overrides"] = {entry: recipe_yield}
        raw["yield_override_notes"] = {entry: "given with --recipe-yield"}
    return validate_manifest(raw), selected, warnings, as_written


if __name__ == "__main__":
    raise SystemExit(main())
