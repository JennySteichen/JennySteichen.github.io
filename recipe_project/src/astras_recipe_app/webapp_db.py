"""
SQLite storage for the local recipe web app.

Per docs/recipe_app_aws_hosting_plan.md "Canonical Recipe Storage": once a
recipe has been imported, THIS DATABASE IS CANONICAL for it. JSON is only
the ingest pipeline's input/output format for turning source documents
into structured data -- it is not re-read as ground truth afterward.
Ownership, sharing, edits, and other app-managed state will live only
here once those features exist, so import_json_recipes() below is a merge
(insert new recipes, update existing ones by id) and never deletes rows.
Wiping the database is a separate, explicit, opt-in action (reset_db())
-- never something import does on its own.

Nothing in this file runs automatically: import_json_recipes() is called
explicitly by import_recipes_to_db.py, not by webapp.py, so "adding
recipes" and "running the web app" stay two separate, separately-timed
operations. The database persists across both web app and import runs.
"""

import json
import logging
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from astras_recipe_app.recipe_ingest import compute_content_hash

logger = logging.getLogger(__name__)

# The connection type callers use, so they need not import sqlite3 themselves.
Connection = sqlite3.Connection

SCHEMA = """
CREATE TABLE IF NOT EXISTS recipes (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    meal_type TEXT NOT NULL,
    content_hash TEXT,
    source_file_path TEXT,
    json_blob TEXT NOT NULL,
    imported_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recipes_meal_type ON recipes(meal_type);
"""


def connect(db_path: str | Path) -> Connection:
    """
    Open a SQLite connection configured per the hosting plan's multi-user
    settings (WAL journal, busy_timeout) even though local dev is
    single-user -- so the same settings carry forward unchanged when this
    code eventually runs on the production host.
    """
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def init_db(db_path: str | Path) -> Connection:
    """Open a connection and ensure the schema exists. Caller closes it."""
    conn = connect(db_path)
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def import_json_recipes(
    conn: Connection,
    json_recipe_dir: str | Path,
    hidden_sections: frozenset[str] = frozenset(),
) -> tuple[int, int, int]:
    """
    Merge recipe JSON files from json_recipe_dir into the recipes table:
    insert new recipes, update existing ones (matched by id) in place.
    Never deletes a row -- a JSON file removed, moved out of
    json_recipe_dir, or excluded since the last run simply stops
    affecting the database rather than causing anything to disappear from
    it. See the module docstring: this database is canonical once a
    recipe is in it.

    Two things are filtered out of what gets imported in the first place:
    - Recipes in hidden_sections (config sections.hidden: staging folders,
      meal plans, the booklet). Their JSON stays on disk, untouched.
    - Duplicate content, for recipes not already in the database: many
      real recipes were ingested more than once before this project had
      duplicate detection (see Plan_Log.md), so several files with
      different ids can hold the same recipe. Recipes written by the
      current ingest pipeline already carry a content_hash; older files
      don't, so it's computed on the fly here the same way
      recipe_ingest.py does for pre-existing recipes. A hash already
      present in the database (this run or an earlier one) or seen
      earlier in this run wins; later files sharing it are skipped. This
      check is skipped for a recipe whose id is already in the database
      -- that's a refresh of a known recipe, not a candidate duplicate,
      and must still update even if its content_hash happens to collide.

    Returns (inserted_count, updated_count, skipped_count).
    """
    json_recipe_dir = Path(json_recipe_dir)
    inserted, updated, skipped = 0, 0, 0

    if not json_recipe_dir.exists():
        return inserted, updated, skipped

    now = datetime.now(UTC).isoformat()
    existing_ids = {row["id"] for row in conn.execute("SELECT id FROM recipes")}
    seen_hashes = {
        row["content_hash"]
        for row in conn.execute("SELECT content_hash FROM recipes WHERE content_hash IS NOT NULL")
    }

    for json_path in sorted(json_recipe_dir.rglob("*.json")):
        try:
            raw = json_path.read_text(encoding="utf-8")
            recipe = json.loads(raw)
            recipe_id = recipe["id"]
            title = recipe["title"]
            meal_type = recipe["meal_type"]
        except (OSError, json.JSONDecodeError, KeyError) as e:
            logger.warning("Skipping unreadable recipe JSON %s: %s", json_path, e)
            skipped += 1
            continue

        if meal_type in hidden_sections:
            skipped += 1
            continue

        is_update = recipe_id in existing_ids

        content_hash = recipe.get("content_hash")
        if not content_hash:
            try:
                content_hash = compute_content_hash(recipe)
            except KeyError:
                content_hash = None  # malformed enough that dedup can't run; still import it

        if content_hash is not None and not is_update:
            if content_hash in seen_hashes:
                skipped += 1
                continue
            seen_hashes.add(content_hash)

        conn.execute(
            """
            INSERT INTO recipes
                (id, title, meal_type, content_hash, source_file_path, json_blob, imported_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title=excluded.title,
                meal_type=excluded.meal_type,
                content_hash=excluded.content_hash,
                source_file_path=excluded.source_file_path,
                json_blob=excluded.json_blob,
                imported_at=excluded.imported_at
            """,
            (
                recipe_id,
                title,
                meal_type,
                content_hash,
                (recipe.get("source") or {}).get("file_path"),
                raw,
                now,
            ),
        )
        existing_ids.add(recipe_id)

        if is_update:
            updated += 1
        else:
            inserted += 1

    conn.commit()
    return inserted, updated, skipped


def reset_db(conn: Connection) -> None:
    """
    Permanently delete every recipe. Destructive, testing/dev only.

    Per docs/recipe_app_aws_hosting_plan.md, this database is canonical
    once a recipe exists in it -- wiping it is never something
    import_json_recipes() or any other automatic process does on its own.
    This function exists only so a deliberate, explicit reset (e.g.
    `import_recipes_to_db.py --reset`) has somewhere to call; nothing in
    this codebase calls it implicitly.
    """
    conn.execute("DELETE FROM recipes")
    conn.commit()


def count_recipes(conn: Connection) -> int:
    """How many recipes are in the database."""
    return conn.execute("SELECT COUNT(*) AS n FROM recipes").fetchone()["n"]


def list_recipes(conn: Connection) -> list[sqlite3.Row]:
    """(id, title, meal_type) for every recipe, ordered for a grouped list view."""
    return conn.execute(
        "SELECT id, title, meal_type FROM recipes ORDER BY meal_type, title"
    ).fetchall()


def get_recipe(conn: Connection, recipe_id: str) -> dict | None:
    """The full recipe dict (parsed from its stored JSON blob), or None."""
    row = conn.execute("SELECT json_blob FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
    if row is None:
        return None
    return json.loads(row["json_blob"])
