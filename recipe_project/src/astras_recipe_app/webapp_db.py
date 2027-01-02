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

# How well a person knows a recipe. `recommended` ("someone else made it and I liked it") is
# for the contributor, who got the recipe from somebody; others pick from the rest.
EXPERIENCES = ("made_often", "made_once", "recommended", "to_try")
CONTRIBUTOR_ONLY_EXPERIENCES = frozenset({"recommended"})
STAR_RANGE = range(1, 6)

# The list filters on a person's own marks: filter name -> a condition on their mark `m`.
MARK_FILTERS = {
    "stars5": "m.stars = 5",
    "made_often": "m.experience = 'made_often'",
    "want_to_try": "m.experience = 'to_try'",
}

# A user is identified by their Cognito issuer and subject together: the subject is permanent
# and unique within one user pool, and the issuer names the pool. The email is for display and
# contact only and never decides who someone is. A user with no identity can't sign in through
# Cognito (stand-in users, imported contributors) until an admin links one by command.
# is_approved and is_admin are set only by an admin command (manage_users.py), never by the web.
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    is_admin INTEGER NOT NULL DEFAULT 0,
    cognito_issuer TEXT,
    cognito_sub TEXT,
    email TEXT,
    is_approved INTEGER NOT NULL DEFAULT 0,
    created_at TEXT,
    admin_told_at TEXT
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
    visibility TEXT NOT NULL DEFAULT 'private' CHECK (visibility IN ('private', 'family')),
    edited_at TEXT,
    photo_file TEXT,
    photo_added_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_recipes_meal_type ON recipes(meal_type);
CREATE TABLE IF NOT EXISTS marks (
    user_id INTEGER NOT NULL REFERENCES users(id),
    recipe_id TEXT NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
    experience TEXT CHECK (experience IN ('made_often', 'made_once', 'recommended', 'to_try')),
    stars INTEGER CHECK (stars BETWEEN 1 AND 5),
    experience_public INTEGER NOT NULL DEFAULT 0,
    stars_public INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, recipe_id)
);
-- Recipes a contributor deleted. Importing the original file again must not bring them back.
CREATE TABLE IF NOT EXISTS deleted_recipes (
    id TEXT PRIMARY KEY,
    deleted_at TEXT NOT NULL
);
-- Who is signed in. Only a hash of each session's cookie value is kept, so a copy of the
-- database can't be used to sign in. Times are UTC, to the second (see sessions.py).
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
"""

# Columns added after the first version of the recipes table, for databases that predate them.
_ADDED_RECIPE_COLUMNS = {
    "owner_id": "INTEGER REFERENCES users(id)",
    "visibility": "TEXT NOT NULL DEFAULT 'private' CHECK (visibility IN ('private', 'family'))",
    "edited_at": "TEXT",
    "photo_file": "TEXT",
    "photo_added_at": "TEXT",  # when it was uploaded; photo_cleanup.py deletes old ones
}


# Columns added after the first version of the users table. Users who already exist when
# is_approved arrives were all added by an admin (by command or by import), so they become
# approved; anyone created by signing in later starts unapproved.
_ADDED_USER_COLUMNS = {
    "cognito_issuer": "TEXT",
    "cognito_sub": "TEXT",
    "email": "TEXT",
    "is_approved": "INTEGER NOT NULL DEFAULT 0",
    "created_at": "TEXT",
    # When the admins were emailed that this person is waiting (notify_admins.py); empty text
    # when an admin dealt with them first, so they never need announcing.
    "admin_told_at": "TEXT",
}
_USER_FIELDS = "id, name, is_admin, is_approved, email, cognito_issuer, cognito_sub, created_at"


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
            if column == "photo_added_at":  # photos from before the limit get the full time
                conn.execute(
                    "UPDATE recipes SET photo_added_at = ? WHERE photo_file IS NOT NULL",
                    (datetime.now(UTC).isoformat(),),
                )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_recipes_owner ON recipes(owner_id)")
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(users)")}
    for column, definition in _ADDED_USER_COLUMNS.items():
        if column not in existing:
            conn.execute(f"ALTER TABLE users ADD COLUMN {column} {definition}")
            if column == "is_approved":
                conn.execute("UPDATE users SET is_approved = 1")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_identity "
        "ON users(cognito_issuer, cognito_sub) WHERE cognito_sub IS NOT NULL"
    )
    conn.commit()
    return conn


class DamagedDatabaseError(Exception):
    """A database file failed SQLite's own check."""


def check_database(db_path: str | Path) -> None:
    """Run SQLite's integrity check on a database file.

    Raises:
        FileNotFoundError: There is no such file (opening it would create an empty one).
        DamagedDatabaseError: It isn't a database, or the check found a problem.
    """
    if not Path(db_path).is_file():
        raise FileNotFoundError(f"There is no database at {db_path}")
    conn = sqlite3.connect(db_path)
    try:
        result = conn.execute("PRAGMA integrity_check").fetchone()[0]
    except sqlite3.DatabaseError as error:
        raise DamagedDatabaseError(f"{Path(db_path).name}: {error}") from error
    finally:
        conn.close()
    if result != "ok":
        raise DamagedDatabaseError(f"{Path(db_path).name}: {result}")


def copy_database(source: str | Path, target: str | Path) -> None:
    """Copy a database that may be in use into one complete, checked file.

    Copying the file itself would miss changes still in SQLite's write-ahead log; this uses
    SQLite's backup, so the copy is the database as it was at one moment.

    Raises:
        FileNotFoundError: There is no database at `source`.
        DamagedDatabaseError: The copy failed SQLite's check.
    """
    if not Path(source).is_file():
        raise FileNotFoundError(f"There is no database at {source}")
    live, copy = connect(source), sqlite3.connect(target)
    try:
        live.backup(copy)
        copy.execute("PRAGMA journal_mode=DELETE")  # one file, with no log beside it
    finally:
        copy.close()
        live.close()
    check_database(target)


def list_photo_files(conn: Connection) -> list[str]:
    """The file name of every photo a recipe was read from."""
    rows = conn.execute(
        "SELECT DISTINCT photo_file FROM recipes WHERE photo_file IS NOT NULL ORDER BY photo_file"
    ).fetchall()
    return [row["photo_file"] for row in rows]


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

    A recipe that has been edited in the app is left as it is and counted as skipped, and a
    recipe a contributor deleted stays deleted.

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
    # Recipes someone has edited in the app: the database copy is the real one, so an import
    # of the original file must not overwrite it.
    edited_ids = {
        row["id"] for row in conn.execute("SELECT id FROM recipes WHERE edited_at IS NOT NULL")
    }

    deleted_ids = {row["id"] for row in conn.execute("SELECT id FROM deleted_recipes")}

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

        if recipe_id in edited_ids or recipe_id in deleted_ids:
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
    """The id of the user called `name` (case ignored); added, approved, if there is none.

    For users an admin adds (by command or by importing their recipes), so a new one is
    approved. An existing user keeps their admin setting: `is_admin` applies to a new user only.
    """
    row = conn.execute("SELECT id FROM users WHERE name = ?", (name,)).fetchone()
    if row is not None:
        return row["id"]
    cursor = conn.execute(
        "INSERT INTO users (name, is_admin, is_approved, created_at) VALUES (?, ?, 1, ?)",
        (name, int(is_admin), datetime.now(UTC).isoformat()),
    )
    conn.commit()
    return cursor.lastrowid or 0


def _free_name(conn: Connection, wanted: str) -> str:
    """`wanted`, or `wanted 2`, `wanted 3`... whichever no user has yet (case ignored)."""
    name, number = wanted, 1
    while conn.execute("SELECT 1 FROM users WHERE name = ?", (name,)).fetchone() is not None:
        number += 1
        name = f"{wanted} {number}"
    return name


def user_for_identity(
    conn: Connection, issuer: str, subject: str, email: str, display_name: str = ""
) -> Row:
    """The user who signs in as this Cognito identity, created if this is their first sign-in.

    A new user is unapproved and not an admin: only an admin command changes that. The name
    is `display_name`, else the part of `email` before the @, with a number added if another
    user has it. An existing user's email is updated when it changed in Cognito. Nobody is
    ever matched by email.

    Raises:
        ValueError: `issuer` or `subject` is empty.
    """
    if not issuer or not subject:
        raise ValueError("A sign-in identity needs an issuer and a subject")
    row = conn.execute(
        f"SELECT {_USER_FIELDS} FROM users WHERE cognito_issuer = ? AND cognito_sub = ?",
        (issuer, subject),
    ).fetchone()
    if row is not None:
        if email and email != row["email"]:
            conn.execute("UPDATE users SET email = ? WHERE id = ?", (email, row["id"]))
            conn.commit()
        user = get_user(conn, row["id"])
        assert user is not None  # just read it
        return user
    wanted = display_name.strip() or email.partition("@")[0].strip() or "New user"
    cursor = conn.execute(
        "INSERT INTO users (name, cognito_issuer, cognito_sub, email, is_admin, is_approved,"
        " created_at) VALUES (?, ?, ?, ?, 0, 0, ?)",
        (_free_name(conn, wanted), issuer, subject, email, datetime.now(UTC).isoformat()),
    )
    conn.commit()
    user = get_user(conn, cursor.lastrowid or 0)
    assert user is not None  # just added
    logger.info("First sign-in created unapproved user %s", user["id"])
    return user


def list_users(conn: Connection) -> list[Row]:
    """Every user, by name: id, name, is_admin, is_approved, email and Cognito identity."""
    return conn.execute(f"SELECT {_USER_FIELDS} FROM users ORDER BY name").fetchall()


def list_pending_users(conn: Connection) -> list[Row]:
    """Users who have signed in but are not approved, oldest first."""
    return conn.execute(
        f"SELECT {_USER_FIELDS} FROM users WHERE is_approved = 0 ORDER BY created_at, id"
    ).fetchall()


def list_unannounced_users(conn: Connection) -> list[int]:
    """The ids of people waiting for approval whom the admins haven't been told about."""
    rows = conn.execute(
        "SELECT id FROM users WHERE is_approved = 0 AND cognito_sub IS NOT NULL"
        " AND admin_told_at IS NULL ORDER BY id"
    ).fetchall()
    return [row["id"] for row in rows]


def last_announcement(conn: Connection) -> str | None:
    """When the admins were last told that someone is waiting, or None."""
    return conn.execute(
        "SELECT MAX(admin_told_at) AS last FROM users WHERE admin_told_at != ''"
    ).fetchone()["last"]


def mark_announced(conn: Connection, user_ids: list[int], told_at: str) -> None:
    """Remember that the admins have been told about these people."""
    with conn:
        conn.executemany(
            "UPDATE users SET admin_told_at = ? WHERE id = ?",
            [(told_at, user_id) for user_id in user_ids],
        )


def get_user(conn: Connection, user_id: int) -> Row | None:
    """The user with this id (id, name, is_admin, is_approved, email, identity), or None."""
    return conn.execute(f"SELECT {_USER_FIELDS} FROM users WHERE id = ?", (user_id,)).fetchone()


def set_approved(conn: Connection, user_id: int, approved: bool) -> bool:
    """Approve a user, or take their approval away. False when there is no such user.

    Taking approval away also signs them out everywhere. For the admin command only; nothing
    on the web calls it.
    """
    with conn:
        cursor = conn.execute(
            "UPDATE users SET is_approved = ?, admin_told_at = COALESCE(admin_told_at, '')"
            " WHERE id = ?",
            (int(approved), user_id),
        )
        if not approved:
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    return cursor.rowcount > 0


def set_admin(conn: Connection, user_id: int, is_admin: bool) -> bool:
    """Make a user an admin, or stop them being one. False when there is no such user.

    For the admin command only; nothing on the web calls it.
    """
    cursor = conn.execute("UPDATE users SET is_admin = ? WHERE id = ?", (int(is_admin), user_id))
    conn.commit()
    return cursor.rowcount > 0


class LinkError(Exception):
    """A sign-in identity can't be linked to that user; the message says why."""


def link_identity(conn: Connection, from_user_id: int, to_user_id: int) -> None:
    """Move the sign-in identity of a newly signed-in user onto an existing user.

    For an existing user (such as an imported contributor) who then signs in through Cognito:
    the sign-in made a new, empty user, and this gives its identity and email to the existing
    one and deletes the new one. Approval and admin are not changed.

    Raises:
        LinkError: Either user is missing, they are the same user, the first has no identity,
            the second already has one, or the first already owns recipes or marks.
    """
    source, target = get_user(conn, from_user_id), get_user(conn, to_user_id)
    if source is None or target is None:
        raise LinkError("There is no user with that id.")
    if from_user_id == to_user_id:
        raise LinkError("Those are the same user.")
    if source["cognito_sub"] is None:
        raise LinkError(f"{source['name']} has no sign-in to move.")
    if target["cognito_sub"] is not None:
        raise LinkError(f"{target['name']} already has a sign-in.")
    in_use = conn.execute(
        "SELECT (SELECT COUNT(*) FROM recipes WHERE owner_id = :id)"
        " + (SELECT COUNT(*) FROM marks WHERE user_id = :id) AS n",
        {"id": from_user_id},
    ).fetchone()["n"]
    if in_use:
        raise LinkError(f"{source['name']} already has recipes or marks, so it can't be merged.")
    with conn:
        conn.execute("DELETE FROM users WHERE id = ?", (from_user_id,))  # and its sessions
        conn.execute(
            "UPDATE users SET cognito_issuer = ?, cognito_sub = ?, email = ? WHERE id = ?",
            (source["cognito_issuer"], source["cognito_sub"], source["email"], to_user_id),
        )


# -------------------------
# Sessions (the rules are in sessions.py)
# -------------------------


def add_session(
    conn: Connection, token_hash: str, user_id: int, created_at: str, expires_at: str
) -> None:
    """Store a new session, and drop every session that expired by `created_at`."""
    with conn:
        conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (created_at,))
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, created_at, expires_at)"
            " VALUES (?, ?, ?, ?)",
            (token_hash, user_id, created_at, expires_at),
        )


def session_user(conn: Connection, token_hash: str, now: str) -> Row | None:
    """The user a session belongs to, if it hasn't expired by `now` and they are approved."""
    return conn.execute(
        f"SELECT {', '.join(f'users.{field}' for field in _USER_FIELDS.split(', '))}"
        " FROM sessions JOIN users ON users.id = sessions.user_id"
        " WHERE sessions.token_hash = ? AND sessions.expires_at > ? AND users.is_approved = 1",
        (token_hash, now),
    ).fetchone()


def delete_session(conn: Connection, token_hash: str) -> None:
    """Forget one session (signing out). Nothing happens if there is no such session."""
    with conn:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))


def delete_user_sessions(conn: Connection, user_id: int) -> int:
    """Sign a user out everywhere. Returns how many sessions were ended."""
    with conn:
        cursor = conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    return cursor.rowcount


def list_recipes_for(conn: Connection, user_id: int, mark_filter: str | None = None) -> list[Row]:
    """(id, title, meal_type, visibility, my_stars) of the recipes this user may see, ordered
    for a grouped list.

    A user sees the recipes shared with the family and their own, private or not. With a
    `mark_filter` (a key of MARK_FILTERS) only the recipes whose mark by this user matches.

    Raises:
        ValueError: `mark_filter` is not one of MARK_FILTERS.
    """
    if mark_filter is not None and mark_filter not in MARK_FILTERS:
        raise ValueError(f"mark_filter must be one of {sorted(MARK_FILTERS)}, not {mark_filter!r}")
    # The condition comes from the fixed MARK_FILTERS table, never from the request.
    condition = f"AND {MARK_FILTERS[mark_filter]}" if mark_filter else ""
    return conn.execute(
        f"""
        SELECT r.id, r.title, r.meal_type, r.visibility, m.stars AS my_stars
        FROM recipes r
        LEFT JOIN marks m ON m.recipe_id = r.id AND m.user_id = :user
        WHERE (r.visibility = 'family' OR r.owner_id = :user) {condition}
        ORDER BY r.meal_type, r.title
        """,
        {"user": user_id},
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


# -------------------------
# Experience and stars
# -------------------------


def get_mark(conn: Connection, user_id: int, recipe_id: str) -> dict | None:
    """This user's mark on a recipe: experience, stars and whether each is shown to the
    family; or None when they have none."""
    row = conn.execute(
        """
        SELECT experience, stars, experience_public, stars_public FROM marks
        WHERE user_id = ? AND recipe_id = ?
        """,
        (user_id, recipe_id),
    ).fetchone()
    if row is None:
        return None
    return {
        "experience": row["experience"],
        "stars": row["stars"],
        "experience_public": bool(row["experience_public"]),
        "stars_public": bool(row["stars_public"]),
    }


def set_mark(
    conn: Connection,
    user_id: int,
    recipe_id: str,
    experience: str | None = None,
    stars: int | None = None,
    experience_public: bool = False,
    stars_public: bool = False,
) -> bool:
    """Save this user's mark on a recipe, replacing any earlier one; with neither an
    experience nor stars, remove it.

    The recipe's contributor has an experience that is always shown to the family. Everything
    else, the contributor's stars included, is private unless the matching `*_public` switch
    is on. A user can only mark a recipe they may see.

    Returns:
        True when saved (or removed); False when there is no such recipe or this user may
        not see it.

    Raises:
        ValueError: An unknown experience, stars outside 1 to 5, or `recommended` from
            someone who isn't the contributor.
    """
    if experience is not None and experience not in EXPERIENCES:
        raise ValueError(f"experience must be one of {EXPERIENCES}, not {experience!r}")
    if stars is not None and stars not in STAR_RANGE:
        raise ValueError(f"stars must be from 1 to 5, not {stars!r}")
    recipe = conn.execute(
        "SELECT owner_id, visibility FROM recipes WHERE id = ?", (recipe_id,)
    ).fetchone()
    if recipe is None or not (recipe["visibility"] == "family" or recipe["owner_id"] == user_id):
        return False
    if recipe["owner_id"] == user_id:
        experience_public = experience is not None
    elif experience in CONTRIBUTOR_ONLY_EXPERIENCES:
        raise ValueError(f"only the contributor can choose {experience!r}")

    if experience is None and stars is None:
        conn.execute("DELETE FROM marks WHERE user_id = ? AND recipe_id = ?", (user_id, recipe_id))
    else:
        conn.execute(
            """
            INSERT INTO marks
                (user_id, recipe_id, experience, stars, experience_public, stars_public,
                 updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, recipe_id) DO UPDATE SET
                experience=excluded.experience,
                stars=excluded.stars,
                experience_public=excluded.experience_public,
                stars_public=excluded.stars_public,
                updated_at=excluded.updated_at
            """,
            (
                user_id,
                recipe_id,
                experience,
                stars,
                int(experience is not None and experience_public),
                int(stars is not None and stars_public),
                datetime.now(UTC).isoformat(),
            ),
        )
    conn.commit()
    return True


def public_marks(conn: Connection, recipe_id: str) -> list[dict]:
    """What people have chosen to show about a recipe: for each, their name, whether they
    are the contributor, and the experience and stars they made public (the other is None).

    The contributor first, then the rest by name. People who show nothing are left out.
    """
    rows = conn.execute(
        """
        SELECT users.name, marks.user_id = recipes.owner_id AS is_owner,
               CASE WHEN marks.experience_public THEN marks.experience END AS experience,
               CASE WHEN marks.stars_public THEN marks.stars END AS stars
        FROM marks
        JOIN users ON users.id = marks.user_id
        JOIN recipes ON recipes.id = marks.recipe_id
        WHERE marks.recipe_id = ?
        ORDER BY is_owner DESC, users.name
        """,
        (recipe_id,),
    ).fetchall()
    return [
        {
            "name": row["name"],
            "is_owner": bool(row["is_owner"]),
            "experience": row["experience"],
            "stars": row["stars"],
        }
        for row in rows
        if row["experience"] is not None or row["stars"] is not None
    ]


def update_recipe(conn: Connection, recipe_id: str, user_id: int, recipe: dict) -> bool:
    """Replace a recipe's content with an edited version. Only its owner may.

    The stored title, section and content hash follow the new content, and the recipe is marked as
    edited so that importing the original file again leaves it alone.

    Returns:
        True when saved; False when there is no such recipe or the user doesn't own it.
    """
    cursor = conn.execute(
        """
        UPDATE recipes
        SET title = ?, meal_type = ?, content_hash = ?, json_blob = ?, edited_at = ?
        WHERE id = ? AND owner_id = ?
        """,
        (
            recipe["title"],
            recipe["meal_type"],
            recipe["content_hash"],
            json.dumps(recipe, ensure_ascii=False),
            datetime.now(UTC).isoformat(),
            recipe_id,
            user_id,
        ),
    )
    conn.commit()
    return cursor.rowcount == 1


def list_owned_recipes(conn: Connection, user_id: int, leave_out: str | None = None) -> list[Row]:
    """(id, title, meal_type) of the recipes this user owns, by title; `leave_out` is one id to
    skip (the recipe being merged into)."""
    return conn.execute(
        """
        SELECT id, title, meal_type FROM recipes
        WHERE owner_id = ? AND id IS NOT ? ORDER BY title
        """,
        (user_id, leave_out),
    ).fetchall()


def _forget_recipe(conn: Connection, recipe_id: str) -> str | None:
    """Remove a recipe and its marks, and record its id so an import doesn't bring it back.
    Does not commit. Returns the name of its photo file, if any."""
    row = conn.execute("SELECT photo_file FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
    conn.execute("DELETE FROM recipes WHERE id = ?", (recipe_id,))  # its marks go with it
    conn.execute(
        "INSERT OR REPLACE INTO deleted_recipes (id, deleted_at) VALUES (?, ?)",
        (recipe_id, datetime.now(UTC).isoformat()),
    )
    return row["photo_file"] if row else None


def delete_recipe(conn: Connection, recipe_id: str, user_id: int) -> tuple[bool, str | None]:
    """Delete a recipe for good, with everyone's ratings of it. Only its owner may.

    Returns:
        (True, the recipe's photo file name or None) when deleted, so the caller can remove
        the file; (False, None) when there is no such recipe or the user doesn't own it.
    """
    owned = conn.execute(
        "SELECT 1 FROM recipes WHERE id = ? AND owner_id = ?", (recipe_id, user_id)
    ).fetchone()
    if owned is None:
        return False, None
    photo_file = _forget_recipe(conn, recipe_id)
    conn.commit()
    return True, photo_file


DRAFT_SOURCES = ("photo upload", "pasted text", "text file")


def is_unsaved_draft(conn: Connection, recipe_id: str, user_id: int) -> bool:
    """True when the user's recipe was read from a photo or text and has never been saved
    from the edit form, so Cancel can throw it away."""
    row = conn.execute(
        f"""
        SELECT 1 FROM recipes
        WHERE id = ? AND owner_id = ? AND edited_at IS NULL
          AND json_extract(json_blob, '$.source.file_path')
              IN ({", ".join("?" for _ in DRAFT_SOURCES)})
        """,
        (recipe_id, user_id, *DRAFT_SOURCES),
    ).fetchone()
    return row is not None


def merge_recipes(
    conn: Connection, keep_id: str, other_id: str, user_id: int, merged: dict
) -> tuple[bool, str | None]:
    """Save `merged` as the recipe `keep_id`, then delete `other_id`.

    Only for recipes the user owns.

    `merged` is the finished recipe the person built from the two (recipe_merge); the other's
    photo, and each person's experience and stars, move to the kept recipe where it has none of
    its own. Everything else of the other goes with it, and its id is recorded so an import
    doesn't bring it back.

    Returns:
        (True, the other's photo file name when it was not moved, so the caller can remove it)
        when merged; (False, None) when either recipe is missing, not the user's, or they are
        the same recipe.
    """
    if keep_id == other_id:
        return False, None
    rows = {
        row["id"]: row
        for row in conn.execute(
            "SELECT id, photo_file, photo_added_at FROM recipes"
            " WHERE id IN (?, ?) AND owner_id = ?",
            (keep_id, other_id, user_id),
        )
    }
    if len(rows) != 2:
        return False, None

    # Experience and stars are combined separately for each person: the kept recipe's answer wins,
    # and a missing one comes from the other recipe along with its "show to the family" switch.
    conn.execute(
        """
        INSERT INTO marks
            (user_id, recipe_id, experience, stars, experience_public, stars_public, updated_at)
        SELECT user_id, ?, experience, stars, experience_public, stars_public, updated_at
        FROM marks WHERE recipe_id = ?
        ON CONFLICT(user_id, recipe_id) DO UPDATE SET
            experience = COALESCE(marks.experience, excluded.experience),
            experience_public = CASE WHEN marks.experience IS NULL
                THEN excluded.experience_public ELSE marks.experience_public END,
            stars = COALESCE(marks.stars, excluded.stars),
            stars_public = CASE WHEN marks.stars IS NULL
                THEN excluded.stars_public ELSE marks.stars_public END,
            updated_at = MAX(marks.updated_at, excluded.updated_at)
        """,
        (keep_id, other_id),
    )
    spare_photo = rows[other_id]["photo_file"]
    if rows[keep_id]["photo_file"] is None and spare_photo is not None:
        conn.execute(
            "UPDATE recipes SET photo_file = ?, photo_added_at = ? WHERE id = ?",
            (spare_photo, rows[other_id]["photo_added_at"], keep_id),
        )
        spare_photo = None
    conn.execute(
        """
        UPDATE recipes
        SET title = ?, meal_type = ?, content_hash = ?, json_blob = ?, edited_at = ?
        WHERE id = ?
        """,
        (
            merged["title"],
            merged["meal_type"],
            merged["content_hash"],
            json.dumps(merged, ensure_ascii=False),
            datetime.now(UTC).isoformat(),
            keep_id,
        ),
    )
    _forget_recipe(conn, other_id)
    conn.commit()
    return True, spare_photo


def create_recipe(
    conn: Connection, recipe: dict, owner_id: int, photo_file: str | None = None
) -> None:
    """Add a new recipe owned by this user, private, such as a draft read from a photo.

    Args:
        conn: The connection.
        recipe: The recipe; its `id` must be new.
        owner_id: The user who owns it.
        photo_file: The name of the photo it was read from, kept so the owner can compare.

    Raises:
        sqlite3.IntegrityError: A recipe with this id already exists.
    """
    now = datetime.now(UTC).isoformat()
    conn.execute(
        """
        INSERT INTO recipes
            (id, title, meal_type, content_hash, source_file_path, json_blob, imported_at,
             owner_id, photo_file, photo_added_at)
        VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?, ?)
        """,
        (
            recipe["id"],
            recipe["title"],
            recipe["meal_type"],
            recipe["content_hash"],
            json.dumps(recipe, ensure_ascii=False),
            now,
            owner_id,
            photo_file,
            now if photo_file else None,
        ),
    )
    conn.commit()


def owned_recipe_with_hash(conn: Connection, user_id: int, content_hash: str) -> str | None:
    """The id of this user's newest recipe with this content hash, or None."""
    row = conn.execute(
        "SELECT id FROM recipes WHERE owner_id = ? AND content_hash = ?"
        " ORDER BY imported_at DESC LIMIT 1",
        (user_id, content_hash),
    ).fetchone()
    return row["id"] if row else None


def get_photo_file(conn: Connection, recipe_id: str, user_id: int) -> str | None:
    """The name of the photo a recipe was read from, only for its owner (a photo of a
    cookbook page is not for the family to browse); None for anyone else or when there is none."""
    row = conn.execute(
        "SELECT photo_file FROM recipes WHERE id = ? AND owner_id = ?", (recipe_id, user_id)
    ).fetchone()
    return row["photo_file"] if row else None


def forget_photo(conn: Connection, recipe_id: str, user_id: int) -> str | None:
    """Detach the photo a recipe was read from; the recipe stays. Only its owner may.

    Returns:
        The photo's file name, for the caller to delete, or None when there was none to detach.
    """
    photo_file = get_photo_file(conn, recipe_id, user_id)
    conn.execute(
        "UPDATE recipes SET photo_file = NULL, photo_added_at = NULL WHERE id = ? AND owner_id = ?",
        (recipe_id, user_id),
    )
    conn.commit()
    return photo_file


def list_old_photos(conn: Connection, before: str) -> list[Row]:
    """(id, owner_id, photo_file) of the recipes whose photo was uploaded before this UTC time."""
    return conn.execute(
        "SELECT id, owner_id, photo_file FROM recipes"
        " WHERE photo_file IS NOT NULL AND photo_added_at < ?",
        (before,),
    ).fetchall()


def list_sections(conn: Connection, user_id: int) -> list[str]:
    """The sections (meal types) of the recipes this user may see, alphabetically."""
    rows = conn.execute(
        """
        SELECT DISTINCT meal_type FROM recipes
        WHERE visibility = 'family' OR owner_id = ?
        ORDER BY meal_type
        """,
        (user_id,),
    ).fetchall()
    return [row["meal_type"] for row in rows]
