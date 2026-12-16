"""
Tests for the web app's SQLite layer (webapp_db.py).

Run from recipe_project/:  python -m pytest
"""

import json
import sqlite3
import threading

import pytest

from astras_recipe_app import webapp_db


def write_recipe(folder, recipe):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{recipe['id']}.json").write_text(json.dumps(recipe), encoding="utf-8")


def recipe(recipe_id, title, meal_type="Breakfast", **extra):
    return {
        "id": recipe_id,
        "title": title,
        "meal_type": meal_type,
        "content_hash": f"hash-{recipe_id}",
        "source": {"file_path": "Recipes/a.odt", "file_type": "odt"},
        "ingredients": [],
        "instructions": [],
        **extra,
    }


def test_consolidated_recipe_fields_survive_import(tmp_path):
    consolidated = recipe(
        "oat-bake-1",
        "Oat Bake",
        sources=[{"file_path": "Recipes/a.odt", "file_type": "odt"}],
        variations=[{"label": "Additions", "source_file": "b", "ingredients": ["raisins"]}],
        adaptations=[{"tag": "egg-free", "note": "Use flax.", "source_file": "a"}],
    )
    write_recipe(tmp_path / "json" / "Breakfast", consolidated)
    conn = webapp_db.init_db(tmp_path / "app.db")

    assert webapp_db.import_json_recipes(conn, tmp_path / "json") == (1, 0, 0)
    stored = webapp_db.get_recipe(conn, "oat-bake-1")
    assert stored is not None
    assert stored["variations"] == consolidated["variations"]
    assert stored["adaptations"] == consolidated["adaptations"]
    conn.close()


def test_count_recipes_counts_what_was_imported(tmp_path):
    conn = webapp_db.init_db(tmp_path / "app.db")
    assert webapp_db.count_recipes(conn) == 0

    write_recipe(tmp_path / "recipes", recipe("oat-bake-1", "Oat Bake"))
    write_recipe(tmp_path / "recipes", recipe("granola-1", "Granola"))
    webapp_db.import_json_recipes(conn, tmp_path / "recipes")

    assert webapp_db.count_recipes(conn) == 2
    conn.close()


def test_reset_then_import_replaces_old_recipes(tmp_path):
    conn = webapp_db.init_db(tmp_path / "app.db")
    write_recipe(tmp_path / "old", recipe("directions-1", "Directions"))
    webapp_db.import_json_recipes(conn, tmp_path / "old")

    webapp_db.reset_db(conn)
    write_recipe(tmp_path / "new", recipe("oat-bake-1", "Oat Bake"))
    webapp_db.import_json_recipes(conn, tmp_path / "new")

    assert [row["title"] for row in webapp_db.list_recipes(conn)] == ["Oat Bake"]
    conn.close()


def test_hidden_sections_are_not_imported(tmp_path):
    write_recipe(tmp_path / "json" / "Menus", recipe("plan-1", "Weekly Meal Plan", "Menus"))
    write_recipe(tmp_path / "json" / "Breakfasts", recipe("oat-bake-1", "Oat Bake", "Breakfasts"))
    conn = webapp_db.init_db(tmp_path / "app.db")

    assert webapp_db.import_json_recipes(conn, tmp_path / "json", frozenset({"Menus"})) == (1, 0, 1)
    assert [row["title"] for row in webapp_db.list_recipes(conn)] == ["Oat Bake"]
    conn.close()


# -------------------------
# Safe to build on
# -------------------------


def test_a_connection_for_any_thread_can_be_closed_on_another_thread(tmp_path):
    conn = webapp_db.connect(tmp_path / "app.db", any_thread=True)
    errors = []

    def use_and_close():
        try:
            conn.execute("SELECT 1")
            conn.close()
        except sqlite3.ProgrammingError as e:
            errors.append(e)

    worker = threading.Thread(target=use_and_close)
    worker.start()
    worker.join()

    assert errors == []


def test_a_default_connection_stays_on_its_own_thread(tmp_path):
    conn = webapp_db.connect(tmp_path / "app.db")
    errors = []

    def use():
        try:
            conn.execute("SELECT 1")
        except sqlite3.ProgrammingError as e:
            errors.append(e)

    worker = threading.Thread(target=use)
    worker.start()
    worker.join()
    conn.close()

    assert len(errors) == 1


def test_a_recipe_with_the_old_content_of_an_updated_recipe_is_not_skipped(tmp_path):
    conn = webapp_db.init_db(tmp_path / "app.db")
    write_recipe(tmp_path / "json", recipe("soup-1", "Soup", content_hash="old"))
    webapp_db.import_json_recipes(conn, tmp_path / "json")

    write_recipe(tmp_path / "json", recipe("soup-1", "Soup", content_hash="new"))
    write_recipe(tmp_path / "json", recipe("stew-1", "Stew", content_hash="old"))

    assert webapp_db.import_json_recipes(conn, tmp_path / "json") == (1, 1, 0)
    assert webapp_db.get_recipe(conn, "stew-1") is not None
    conn.close()


def test_the_new_content_of_an_updated_recipe_counts_as_present(tmp_path):
    conn = webapp_db.init_db(tmp_path / "app.db")
    write_recipe(tmp_path / "json", recipe("soup-1", "Soup", content_hash="old"))
    webapp_db.import_json_recipes(conn, tmp_path / "json")

    write_recipe(tmp_path / "json", recipe("soup-1", "Soup", content_hash="new"))
    write_recipe(tmp_path / "json", recipe("soup-2", "Soup Copy", content_hash="new"))

    assert webapp_db.import_json_recipes(conn, tmp_path / "json") == (0, 1, 1)
    assert webapp_db.get_recipe(conn, "soup-2") is None
    conn.close()


def test_a_refreshed_recipe_may_share_a_hash_with_another(tmp_path):
    conn = webapp_db.init_db(tmp_path / "app.db")
    write_recipe(tmp_path / "json", recipe("soup-1", "Soup", content_hash="same"))
    webapp_db.import_json_recipes(conn, tmp_path / "json")

    assert webapp_db.import_json_recipes(conn, tmp_path / "json") == (0, 1, 0)
    conn.close()


# -------------------------
# Users, owners and sharing
# -------------------------


def owned(recipe_id, title, contributor="User 1", **extra):
    return recipe(recipe_id, title, contributor=contributor, **extra)


def test_a_new_recipe_is_owned_by_its_contributor_and_private(tmp_path):
    write_recipe(tmp_path / "json", owned("soup-1", "Soup", "User 1"))
    conn = webapp_db.init_db(tmp_path / "app.db")

    webapp_db.import_json_recipes(conn, tmp_path / "json")

    stored = webapp_db.get_recipe_for(conn, "soup-1", webapp_db.get_or_create_user(conn, "User 1"))
    assert stored is not None
    assert (stored["owner"], stored["visibility"], stored["is_owner"]) == (
        "User 1",
        "private",
        True,
    )
    conn.close()


def test_users_are_found_by_name_ignoring_case_and_keep_their_admin_setting(tmp_path):
    conn = webapp_db.init_db(tmp_path / "app.db")

    first = webapp_db.get_or_create_user(conn, "User 1", is_admin=True)
    again = webapp_db.get_or_create_user(conn, "user 1", is_admin=False)

    assert first == again
    assert [(u["name"], u["is_admin"]) for u in webapp_db.list_users(conn)] == [("User 1", 1)]
    found = webapp_db.get_user(conn, first)
    assert found is not None
    assert found["name"] == "User 1"
    assert webapp_db.get_user(conn, 999) is None
    conn.close()


def test_reimporting_keeps_the_owner_and_the_sharing_setting(tmp_path):
    write_recipe(tmp_path / "json", owned("soup-1", "Soup", "User 1"))
    conn = webapp_db.init_db(tmp_path / "app.db")
    webapp_db.import_json_recipes(conn, tmp_path / "json")
    owner = webapp_db.get_or_create_user(conn, "User 1")
    assert webapp_db.set_visibility(conn, "soup-1", owner, "family")

    write_recipe(tmp_path / "json", owned("soup-1", "Soup", "User 2", content_hash="changed"))
    webapp_db.import_json_recipes(conn, tmp_path / "json")

    stored = webapp_db.get_recipe_for(conn, "soup-1", owner)
    assert stored is not None
    assert (stored["owner"], stored["visibility"]) == ("User 1", "family")
    conn.close()


def test_a_recipe_without_a_contributor_has_no_owner_and_nobody_sees_it(tmp_path):
    write_recipe(tmp_path / "json", recipe("orphan-1", "Orphan"))
    conn = webapp_db.init_db(tmp_path / "app.db")

    webapp_db.import_json_recipes(conn, tmp_path / "json")

    user = webapp_db.get_or_create_user(conn, "User 1", is_admin=True)
    assert webapp_db.get_recipe(conn, "orphan-1") is not None
    assert webapp_db.get_recipe_for(conn, "orphan-1", user) is None
    assert webapp_db.list_recipes_for(conn, user) == []
    conn.close()


def test_a_recipe_without_an_owner_gets_one_when_it_is_imported_again(tmp_path):
    write_recipe(tmp_path / "json", recipe("soup-1", "Soup"))
    conn = webapp_db.init_db(tmp_path / "app.db")
    webapp_db.import_json_recipes(conn, tmp_path / "json")

    write_recipe(tmp_path / "json", owned("soup-1", "Soup", "User 1"))
    webapp_db.import_json_recipes(conn, tmp_path / "json")

    owner = webapp_db.get_or_create_user(conn, "User 1")
    assert webapp_db.get_recipe_for(conn, "soup-1", owner) is not None
    conn.close()


def setup_two_users(tmp_path):
    write_recipe(tmp_path / "json", owned("soup-1", "Soup", "User 1"))
    write_recipe(tmp_path / "json", owned("stew-1", "Stew", "User 2"))
    conn = webapp_db.init_db(tmp_path / "app.db")
    webapp_db.import_json_recipes(conn, tmp_path / "json")
    one = webapp_db.get_or_create_user(conn, "User 1")
    two = webapp_db.get_or_create_user(conn, "User 2")
    return conn, one, two


def test_a_private_recipe_is_seen_only_by_its_owner(tmp_path):
    conn, one, two = setup_two_users(tmp_path)

    assert [r["title"] for r in webapp_db.list_recipes_for(conn, one)] == ["Soup"]
    assert [r["title"] for r in webapp_db.list_recipes_for(conn, two)] == ["Stew"]
    assert webapp_db.get_recipe_for(conn, "soup-1", two) is None
    conn.close()


def test_a_shared_recipe_is_seen_by_everyone_and_can_be_made_private_again(tmp_path):
    conn, one, two = setup_two_users(tmp_path)

    assert webapp_db.set_visibility(conn, "soup-1", one, "family")
    shared = webapp_db.get_recipe_for(conn, "soup-1", two)
    assert shared is not None
    assert (shared["owner"], shared["is_owner"]) == ("User 1", False)
    assert [r["title"] for r in webapp_db.list_recipes_for(conn, two)] == ["Soup", "Stew"]

    assert webapp_db.set_visibility(conn, "soup-1", one, "private")
    assert webapp_db.get_recipe_for(conn, "soup-1", two) is None
    conn.close()


def test_only_the_owner_can_change_who_sees_a_recipe(tmp_path):
    conn, one, two = setup_two_users(tmp_path)

    assert not webapp_db.set_visibility(conn, "soup-1", two, "family")
    assert not webapp_db.set_visibility(conn, "no-such-recipe", one, "family")
    assert webapp_db.get_recipe_for(conn, "soup-1", two) is None
    conn.close()


def test_an_unknown_sharing_setting_is_refused(tmp_path):
    conn, one, _ = setup_two_users(tmp_path)

    with pytest.raises(ValueError, match="visibility"):
        webapp_db.set_visibility(conn, "soup-1", one, "public")
    conn.close()


def test_a_database_made_before_owners_gains_the_columns_and_keeps_its_recipes(tmp_path):
    db_path = tmp_path / "old.db"
    old = sqlite3.connect(db_path)
    old.executescript(
        """
        CREATE TABLE recipes (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, meal_type TEXT NOT NULL,
            content_hash TEXT, source_file_path TEXT, json_blob TEXT NOT NULL,
            imported_at TEXT NOT NULL
        );
        INSERT INTO recipes VALUES
            ('soup-1', 'Soup', 'Soups', 'h', NULL, '{"id": "soup-1"}', 'now');
        """
    )
    old.commit()
    old.close()

    conn = webapp_db.init_db(db_path)
    row = conn.execute("SELECT owner_id, visibility FROM recipes").fetchone()
    webapp_db.init_db(db_path).close()  # a second start changes nothing

    assert (row["owner_id"], row["visibility"]) == (None, "private")
    conn.close()
