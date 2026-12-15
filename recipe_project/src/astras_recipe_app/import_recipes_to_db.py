"""
Dev/test tool: bulk-load recipe JSON files into the local web app's
SQLite database.

This is NOT the "adding recipes" feature -- it's how we're populating the
database for now, while building/testing the app, by pulling from what
the ingest pipeline has already produced. Implementation Order step 4 in
docs/recipe_app_aws_hosting_plan.md is the real feature: a user upload
endpoint that adds recipes one at a time through the running app, with
its own (similar-in-spirit but separately-built) merge logic. Don't
confuse the two -- this script goes away or gets repurposed once that
exists; it isn't the thing to extend into it.

Deliberately separate from webapp.py: adding recipes to the database and
running the web server are two different operations that happen at
different times. The database persists between runs of both -- webapp.py
never calls this, and this script never wipes existing data unless you
explicitly pass --reset (see docs/recipe_app_aws_hosting_plan.md
"Canonical Recipe Storage": once a recipe is in the database, it's
canonical, so deleting it is never a routine/automatic thing).

Re-run this (without --reset) whenever json_files/ has changed and you
want the web app to pick up the update:

    python -m astras_recipe_app.import_recipes_to_db

To wipe the database during testing, pass --reset explicitly:

    python -m astras_recipe_app.import_recipes_to_db --reset
"""

import argparse
import logging
from pathlib import Path

from astras_recipe_app import webapp_db
from astras_recipe_app.config_utils import DEFAULT_CONFIG_PATH, load_config, require_dir
from astras_recipe_app.formatting_utils import hidden_sections
from astras_recipe_app.logging_utils import configure_logging

CONFIG_PATH = DEFAULT_CONFIG_PATH
logger = logging.getLogger(__name__)


def main():
    """Command line: import recipe JSON into the web app's database; `--reset` empties it first."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Destructive: permanently delete all recipes already in the database "
        "before importing. Testing/dev only -- never the default.",
    )
    parser.add_argument(
        "--json_dir",
        help="Import recipe JSON from this folder instead of paths.json_recipe_dir "
        "(e.g. the consolidated output of recipe_dedup.py).",
    )
    args = parser.parse_args()

    config = load_config(CONFIG_PATH)
    configure_logging(config.get("logging", {}).get("level", "INFO"))
    json_recipe_dir = require_dir(config, "json_recipe_dir", args.json_dir)
    db_path = Path(config["paths"].get("webapp_db", "../data/webapp.db"))

    conn = webapp_db.init_db(db_path)

    if args.reset:
        existing = conn.execute("SELECT COUNT(*) AS n FROM recipes").fetchone()["n"]
        logger.warning(
            "--reset passed: permanently deleting %s existing recipe(s) from %s",
            existing,
            db_path,
        )
        webapp_db.reset_db(conn)

    inserted, updated, skipped = webapp_db.import_json_recipes(
        conn, json_recipe_dir, hidden_sections(config)
    )
    conn.close()

    logger.info(
        "Inserted %s, updated %s, skipped %s from %s",
        inserted,
        updated,
        skipped,
        json_recipe_dir,
    )
    logger.info("Database: %s", db_path)


if __name__ == "__main__":
    main()
