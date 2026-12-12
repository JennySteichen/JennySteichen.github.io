"""Export an externally selected menu and its recipes as an ODT meal plan."""

import argparse
import logging
from datetime import date
from pathlib import Path

from config_utils import ConfigError, load_config
from logging_utils import configure_logging
from meal_plan import (
    MealPlanError,
    aggregate_groceries,
    load_manifest,
    load_selected_recipes,
    scale_recipe,
)
from render_meal_plan_odt import render_meal_plan_odt

logger = logging.getLogger(__name__)
CODE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = CODE_DIR.parent


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Export a selected menu manifest to a scaled ODT meal-plan document."
    )
    parser.add_argument(
        "--manifest",
        required=True,
        type=Path,
        help="JSON file describing the already selected menu, recipes, and prep notes",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=CODE_DIR / "config.yaml",
        help="Project YAML configuration (default: code/config.yaml)",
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

    try:
        config = load_config(args.config)
        configure_logging(config.get("logging", {}).get("level", "INFO"))
        recipe_dir = args.recipe_json_dir or config["paths"].get("json_recipe_dir")
        if recipe_dir is None:
            raise MealPlanError(
                "Recipe JSON directory is not configured; set paths.json_recipe_dir "
                "or pass --recipe-json-dir"
            )
        manifest = load_manifest(args.manifest)
        selected = load_selected_recipes(Path(recipe_dir), manifest.recipe_ids)
        scaled = [
            scale_recipe(
                selected[recipe_id],
                manifest.target_servings,
                manifest.serving_overrides.get(recipe_id),
                manifest.yield_override_notes.get(recipe_id),
            )
            for recipe_id in manifest.recipe_ids
        ]
        groceries = aggregate_groceries(
            scaled,
            manifest.grocery_sections,
            manifest.additional_groceries,
            manifest.target_servings,
        )
        printed_date = date.today()
        output_path = args.output or (
            PROJECT_ROOT / "data" / "meal_plans" / f"{printed_date.strftime('%Y%m%d')}MealPlan.odt"
        )
        if output_path.exists():
            raise MealPlanError(
                f"Output already exists: {output_path}. Choose another path with --output."
            )
        render_meal_plan_odt(manifest, scaled, groceries, printed_date, output_path)
    except (ConfigError, MealPlanError, OSError) as error:
        parser.error(str(error))

    logger.info("Created meal plan: %s", output_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
