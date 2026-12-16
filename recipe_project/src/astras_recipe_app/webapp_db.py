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
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from astras_recipe_app.recipe_ingest import compute_content_hash

logger = logging.getLogger(__name__)

# The connection type callers use, so they need not import sqlite3 themselves.
Connection = sqlite3.Connection
Row = sqlite3.Row

VISIBILITIES = ("private", "family")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    is_admin INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS recipes (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    meal_type TEXT NOT NULL,
    content_hash TEXT,
    source_file_path TEXT,
    json_blob TEXT NOT NULL,
    imported_at TEXT NOT NULL,
    owner_id INTEGER REFERENCES users(id),
    visibility TEXT NOT NULL DEFAULT 'private' CHECK (visibility IN ('private', 'family'))
);
CREATE INDEX IF NOT EXISTS idx_recipes_meal_type ON recipes(meal_type);
"""

# Columns added after the first version of the recipes table, for databases that predate them.
_ADDED_RECIPE_COLUMNS = {
    "owner_id": "INTEGER REFERENCES users(id)",
    "visibility": "TEXT NOT NULL DEFAULT 'private' CHECK (visibility IN ('private', 'family'))",
}


def connect(db_path: str | Path, *, any_thread: bool = False) -> Connection:
    """
    Open a SQLite connection configured per the hosting plan's multi-user
    settings (WAL journal, busy_timeout) even though local dev is
    single-user -- so the same settings carry forward unchanged when this
    code eventually runs on the production host.

    A connection may only be used on the thread that opened it, unless
    `any_thread` is set. Set it only for a connection that one caller uses at
    a time and that is never shared, such as one connection per web request:
    FastAPI may open it, use it and close it on three different threads.
    """
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=not any_thread)
    conn.row_factory = Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def init_db(db_path: str | Path) -> Connection:
    """Open a connection and ensure the schema exists. Caller closes it."""
    conn = connect(db_path)
    conn.executescript(SCHEMA)
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(recipes)")}
    for column, definition in _ADDED_RECIPE_COLUMNS.items():
        if column not in existing:
            conn.execute(f"ALTER TABLE recipes ADD COLUMN {column} {definition}")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_recipes_owner ON recipes(owner_id)")
    conn.commit()
    return conn


def _owner_for(conn: Connection, recipe: dict, owner_ids: dict[str, int]) -> int | None:
    """The id of the user named as the recipe's contributor (added if new), or None."""
    name = str(recipe.get("contributor") or "").strip()
    if not name:
        logger.warning("Recipe %s has no contributor, so it has no owner", recipe.get("id"))
        return None
    if name not in owner_ids:
        owner_ids[name] = get_or_create_user(conn, name)
    return owner_ids[name]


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
      present in the database (this run or an earlier one) wins; later
      files sharing it are skipped. This check is skipped for a recipe
      whose id is already in the database -- that's a refresh of a known
      recipe, not a candidate duplicate, and must still update even if its
      content_hash happens to collide. A refreshed recipe's hash is
      replaced, not added to: its old content no longer counts as present.

    A new recipe is owned by the user named as its contributor and starts
    `private`. An existing recipe keeps its owner and its sharing setting; it
    gets an owner only if it had none.

    Returns (inserted_count, updated_count, skipped_count).
    """
    json_recipe_dir = Path(json_recipe_dir)
    inserted, updated, skipped = 0, 0, 0

    if not json_recipe_dir.exists():
        return inserted, updated, skipped

    now = datetime.now(UTC).isoformat()
    # Each recipe's current hash, and how many recipes hold each hash. A recipe
    # that is updated gives up its old hash and takes its new one, so a different
    # recipe with the old content is no longer skipped as a duplicate of it.
    hash_of_id = {
        row["id"]: row["content_hash"]
        for row in conn.execute("SELECT id, content_hash FROM recipes")
    }
    hash_counts = Counter(h for h in hash_of_id.values() if h is not None)
    owner_ids: dict[str, int] = {}  # contributor name -> user id, looked up once per name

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

        is_update = recipe_id in hash_of_id

        content_hash = recipe.get("content_hash")
        if not content_hash:
            try:
                content_hash = compute_content_hash(recipe)
            except KeyError:
                content_hash = None  # malformed enough that dedup can't run; still import it

        if content_hash is not None and not is_update and hash_counts[content_hash] > 0:
            skipped += 1
            continue

        conn.execute(
            """
            INSERT INTO recipes
                (id, title, meal_type, content_hash, source_file_path, json_blob, imported_at,
                 owner_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title=excluded.title,
                meal_type=excluded.meal_type,
                content_hash=excluded.content_hash,
                source_file_path=excluded.source_file_path,
                json_blob=excluded.json_blob,
                imported_at=excluded.imported_at,
                owner_id=COALESCE(recipes.owner_id, excluded.owner_id)
            """,
            (
                recipe_id,
                title,
                meal_type,
                content_hash,
                (recipe.get("source") or {}).get("file_path"),
                raw,
                now,
                _owner_for(conn, recipe, owner_ids),
            ),
        )
        old_hash = hash_of_id.get(recipe_id)
        if old_hash is not None:
            hash_counts[old_hash] -= 1
        if content_hash is not None:
            hash_counts[content_hash] += 1
        hash_of_id[recipe_id] = content_hash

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


def list_recipes(conn: Connection) -> list[Row]:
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


# -------------------------
# Users and sharing
# -------------------------


def get_or_create_user(conn: Connection, name: str, is_admin: bool = False) -> int:
    """The id of the user called `name` (case ignored); added if there is none.

    An existing user keeps their admin setting: `is_admin` applies to a new user only.
    """
    row = conn.execute("SELECT id FROM users WHERE name = ?", (name,)).fetchone()
    if row is not None:
        return row["id"]
    cursor = conn.execute("INSERT INTO users (name, is_admin) VALUES (?, ?)", (name, int(is_admin)))
    conn.commit()
    return cursor.lastrowid or 0


def list_users(conn: Connection) -> list[Row]:
    """(id, name, is_admin) for every user, by name."""
    return conn.execute("SELECT id, name, is_admin FROM users ORDER BY name").fetchall()


def get_user(conn: Connection, user_id: int) -> Row | None:
    """The user with this id (id, name, is_admin), or None."""
    return conn.execute("SELECT id, name, is_admin FROM users WHERE id = ?", (user_id,)).fetchone()


def list_recipes_for(conn: Connection, user_id: int) -> list[Row]:
    """(id, title, meal_type, visibility) of the recipes this user may see, ordered for a
    grouped list.

    A user sees the recipes shared with the family and their own, private or not.
    """
    return conn.execute(
        """
        SELECT id, title, meal_type, visibility FROM recipes
        WHERE visibility = 'family' OR owner_id = ?
        ORDER BY meal_type, title
        """,
        (user_id,),
    ).fetchall()


def get_recipe_for(conn: Connection, recipe_id: str, user_id: int) -> dict | None:
    """The recipe, with its `owner` name and `visibility` added, or None when this user
    may not see it (the same answer as for a recipe that doesn't exist)."""
    row = conn.execute(
        """
        SELECT recipes.json_blob, recipes.visibility, recipes.owner_id, users.name AS owner
        FROM recipes LEFT JOIN users ON users.id = recipes.owner_id
        WHERE recipes.id = ?
        """,
        (recipe_id,),
    ).fetchone()
    if row is None or not (row["visibility"] == "family" or row["owner_id"] == user_id):
        return None
    recipe = json.loads(row["json_blob"])
    recipe["owner"] = row["owner"]
    recipe["visibility"] = row["visibility"]
    recipe["is_owner"] = row["owner_id"] == user_id
    return recipe


def set_visibility(conn: Connection, recipe_id: str, user_id: int, visibility: str) -> bool:
    """Set a recipe's sharing to `private` or `family`. Only its owner may.

    Returns:
        True when it was changed (or already set), False when there is no such recipe
        or the user doesn't own it.

    Raises:
        ValueError: `visibility` is not one of the allowed settings.
    """
    if visibility not in VISIBILITIES:
        raise ValueError(f"visibility must be one of {VISIBILITIES}, not {visibility!r}")
    cursor = conn.execute(
        "UPDATE recipes SET visibility = ? WHERE id = ? AND owner_id = ?",
        (visibility, recipe_id, user_id),
    )
    conn.commit()
    return cursor.rowcount == 1
