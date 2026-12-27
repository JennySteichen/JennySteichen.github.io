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


# -------------------------
# Experience and stars
# -------------------------


def test_a_mark_is_saved_replaced_and_removed(tmp_path):
    conn, one, two = setup_two_users(tmp_path)
    webapp_db.set_visibility(conn, "soup-1", one, "family")

    assert webapp_db.get_mark(conn, two, "soup-1") is None
    assert webapp_db.set_mark(conn, two, "soup-1", "made_once", 4)
    assert webapp_db.get_mark(conn, two, "soup-1") == {
        "experience": "made_once",
        "stars": 4,
        "experience_public": False,
        "stars_public": False,
    }

    assert webapp_db.set_mark(conn, two, "soup-1", None, 5, stars_public=True)
    mark = webapp_db.get_mark(conn, two, "soup-1")
    assert mark is not None
    assert (mark["experience"], mark["stars"], mark["stars_public"]) == (None, 5, True)

    assert webapp_db.set_mark(conn, two, "soup-1")
    assert webapp_db.get_mark(conn, two, "soup-1") is None
    conn.close()


def test_a_public_switch_without_a_value_is_not_kept(tmp_path):
    conn, one, two = setup_two_users(tmp_path)
    webapp_db.set_visibility(conn, "soup-1", one, "family")

    webapp_db.set_mark(
        conn, two, "soup-1", "to_try", None, experience_public=True, stars_public=True
    )

    mark = webapp_db.get_mark(conn, two, "soup-1")
    assert mark is not None
    assert (mark["experience_public"], mark["stars_public"]) == (True, False)
    conn.close()


def test_marks_start_private_and_public_ones_show_with_names(tmp_path):
    conn, one, two = setup_two_users(tmp_path)
    webapp_db.set_visibility(conn, "soup-1", one, "family")
    webapp_db.set_mark(conn, one, "soup-1", "made_often")
    webapp_db.set_mark(conn, two, "soup-1", "made_once", 5)

    assert webapp_db.public_marks(conn, "soup-1") == [
        {"name": "User 1", "is_owner": True, "experience": "made_often", "stars": None}
    ]

    webapp_db.set_mark(conn, two, "soup-1", "made_once", 5, stars_public=True)
    assert webapp_db.public_marks(conn, "soup-1") == [
        {"name": "User 1", "is_owner": True, "experience": "made_often", "stars": None},
        {"name": "User 2", "is_owner": False, "experience": None, "stars": 5},
    ]
    conn.close()


def test_the_contributors_experience_is_always_public_and_their_stars_are_their_choice(
    tmp_path,
):
    conn, one, _ = setup_two_users(tmp_path)

    assert webapp_db.set_mark(conn, one, "soup-1", "to_try", experience_public=False)
    mark = webapp_db.get_mark(conn, one, "soup-1")
    assert mark is not None
    assert mark["experience_public"] is True

    assert webapp_db.set_mark(conn, one, "soup-1", "made_once", 5)
    assert webapp_db.public_marks(conn, "soup-1") == [
        {"name": "User 1", "is_owner": True, "experience": "made_once", "stars": None}
    ]
    assert webapp_db.set_mark(conn, one, "soup-1", "made_once", 5, stars_public=True)
    assert webapp_db.public_marks(conn, "soup-1")[0]["stars"] == 5
    conn.close()


def test_only_the_contributor_can_choose_recommended(tmp_path):
    conn, one, two = setup_two_users(tmp_path)
    webapp_db.set_visibility(conn, "soup-1", one, "family")

    assert webapp_db.set_mark(conn, one, "soup-1", "recommended")
    with pytest.raises(ValueError, match="contributor"):
        webapp_db.set_mark(conn, two, "soup-1", "recommended")
    conn.close()


def test_a_recipe_you_cannot_see_cannot_be_marked(tmp_path):
    conn, one, two = setup_two_users(tmp_path)

    assert not webapp_db.set_mark(conn, two, "soup-1", "made_once", 5)
    assert not webapp_db.set_mark(conn, two, "no-such-recipe", "made_once")
    assert webapp_db.get_mark(conn, two, "soup-1") is None
    conn.close()


@pytest.mark.parametrize(
    "experience, stars", [("great", None), (None, 0), (None, 6), ("made_once", 2.5)]
)
def test_an_unknown_experience_or_star_count_is_refused(tmp_path, experience, stars):
    conn, one, two = setup_two_users(tmp_path)
    webapp_db.set_visibility(conn, "soup-1", one, "family")

    with pytest.raises(ValueError):
        webapp_db.set_mark(conn, two, "soup-1", experience, stars)
    conn.close()


def test_the_list_can_show_only_what_a_user_marked(tmp_path):
    write_recipe(tmp_path / "json", owned("a-1", "Apple Pie", "User 1"))
    write_recipe(tmp_path / "json", owned("b-1", "Bean Stew", "User 1"))
    write_recipe(tmp_path / "json", owned("c-1", "Carrot Soup", "User 1"))
    conn = webapp_db.init_db(tmp_path / "app.db")
    webapp_db.import_json_recipes(conn, tmp_path / "json")
    one = webapp_db.get_or_create_user(conn, "User 1")
    two = webapp_db.get_or_create_user(conn, "User 2")
    for recipe_id in ("a-1", "b-1", "c-1"):
        webapp_db.set_visibility(conn, recipe_id, one, "family")
    webapp_db.set_mark(conn, two, "a-1", "made_often", 5)
    webapp_db.set_mark(conn, two, "b-1", "to_try", 3)
    webapp_db.set_mark(conn, one, "c-1", "made_often")

    def titles(user, mark_filter=None):
        return [r["title"] for r in webapp_db.list_recipes_for(conn, user, mark_filter)]

    assert titles(two) == ["Apple Pie", "Bean Stew", "Carrot Soup"]
    assert titles(two, "stars5") == ["Apple Pie"]
    assert titles(two, "made_often") == ["Apple Pie"]
    assert titles(two, "want_to_try") == ["Bean Stew"]
    assert titles(one, "made_often") == ["Carrot Soup"]
    assert titles(one, "stars5") == []
    stars = {r["title"]: r["my_stars"] for r in webapp_db.list_recipes_for(conn, two)}
    assert stars == {"Apple Pie": 5, "Bean Stew": 3, "Carrot Soup": None}
    with pytest.raises(ValueError, match="mark_filter"):
        webapp_db.list_recipes_for(conn, two, "all; DROP TABLE recipes")
    conn.close()


def test_resetting_the_recipes_removes_their_marks(tmp_path):
    conn, one, _ = setup_two_users(tmp_path)
    webapp_db.set_mark(conn, one, "soup-1", "made_often")

    webapp_db.reset_db(conn)

    assert conn.execute("SELECT COUNT(*) AS n FROM marks").fetchone()["n"] == 0
    conn.close()


# -------------------------
# Editing
# -------------------------


def stored_recipe(conn, recipe_id):
    found = webapp_db.get_recipe(conn, recipe_id)
    assert found is not None
    return found


def test_the_owner_can_replace_a_recipe_and_nobody_else_can(tmp_path):
    conn, one, two = setup_two_users(tmp_path)
    webapp_db.set_visibility(conn, "soup-1", one, "family")
    edited = {**stored_recipe(conn, "soup-1"), "title": "Better Soup", "content_hash": "new"}

    assert not webapp_db.update_recipe(conn, "soup-1", two, edited)
    assert not webapp_db.update_recipe(conn, "no-such-recipe", one, edited)
    assert stored_recipe(conn, "soup-1")["title"] == "Soup"

    assert webapp_db.update_recipe(conn, "soup-1", one, edited)
    stored = webapp_db.get_recipe(conn, "soup-1")
    assert stored is not None
    assert stored["title"] == "Better Soup"
    listed = [r["title"] for r in webapp_db.list_recipes_for(conn, one)]
    assert listed == ["Better Soup"]
    row = conn.execute("SELECT content_hash, edited_at FROM recipes WHERE id = 'soup-1'").fetchone()
    assert row["content_hash"] == "new"
    assert row["edited_at"] is not None
    conn.close()


def test_importing_the_original_file_again_does_not_undo_an_edit(tmp_path):
    conn, one, _ = setup_two_users(tmp_path)
    edited = {**stored_recipe(conn, "soup-1"), "title": "Better Soup", "content_hash": "new"}
    webapp_db.update_recipe(conn, "soup-1", one, edited)

    result = webapp_db.import_json_recipes(conn, tmp_path / "json")

    assert result == (0, 1, 1)  # the unedited stew refreshes; the edited soup is skipped
    stored = webapp_db.get_recipe(conn, "soup-1")
    assert stored is not None
    assert stored["title"] == "Better Soup"
    conn.close()


def test_a_database_made_before_editing_gains_the_column(tmp_path):
    db_path = tmp_path / "old.db"
    conn = webapp_db.init_db(db_path)
    conn.execute("ALTER TABLE recipes DROP COLUMN edited_at")
    conn.commit()
    conn.close()

    conn = webapp_db.init_db(db_path)

    columns = {row["name"] for row in conn.execute("PRAGMA table_info(recipes)")}
    assert "edited_at" in columns
    conn.close()


# -------------------------
# Drafts from photos
# -------------------------


def test_a_new_recipe_is_private_and_owned_by_its_creator(tmp_path):
    conn = webapp_db.init_db(tmp_path / "app.db")
    one = webapp_db.get_or_create_user(conn, "User 1")
    two = webapp_db.get_or_create_user(conn, "User 2")

    webapp_db.create_recipe(conn, recipe("draft-1", "Draft", "Uploaded"), one, "draft-1.jpg")

    mine = webapp_db.get_recipe_for(conn, "draft-1", one)
    assert mine is not None
    assert (mine["owner"], mine["visibility"]) == ("User 1", "private")
    assert webapp_db.get_recipe_for(conn, "draft-1", two) is None
    conn.close()


@pytest.mark.parametrize("source", ["photo upload", "pasted text", "text file"])
def test_a_draft_from_a_photo_or_text_is_unsaved_until_it_is_edited(tmp_path, source):
    conn = webapp_db.init_db(tmp_path / "app.db")
    one = webapp_db.get_or_create_user(conn, "User 1")
    two = webapp_db.get_or_create_user(conn, "User 2")
    draft = recipe("draft-1", "Draft", "Other", source={"file_path": source, "file_type": "txt"})
    webapp_db.create_recipe(conn, draft, one)

    assert webapp_db.is_unsaved_draft(conn, "draft-1", one)
    assert not webapp_db.is_unsaved_draft(conn, "draft-1", two)
    webapp_db.update_recipe(conn, "draft-1", one, draft)
    assert not webapp_db.is_unsaved_draft(conn, "draft-1", one)
    conn.close()


def test_an_imported_recipe_is_never_an_unsaved_draft(tmp_path):
    conn, one, _ = setup_two_users(tmp_path)

    assert not webapp_db.is_unsaved_draft(conn, "soup-1", one)
    conn.close()


def test_a_recipe_id_cannot_be_used_twice(tmp_path):
    conn = webapp_db.init_db(tmp_path / "app.db")
    one = webapp_db.get_or_create_user(conn, "User 1")
    webapp_db.create_recipe(conn, recipe("draft-1", "Draft", "Uploaded"), one)

    with pytest.raises(sqlite3.IntegrityError):
        webapp_db.create_recipe(conn, recipe("draft-1", "Again", "Uploaded"), one)
    conn.close()


def test_only_the_owner_gets_the_photo_name_even_when_the_recipe_is_shared(tmp_path):
    conn = webapp_db.init_db(tmp_path / "app.db")
    one = webapp_db.get_or_create_user(conn, "User 1")
    two = webapp_db.get_or_create_user(conn, "User 2")
    webapp_db.create_recipe(conn, recipe("draft-1", "Draft", "Uploaded"), one, "draft-1.jpg")
    webapp_db.create_recipe(conn, recipe("plain-1", "Plain", "Uploaded"), one)
    webapp_db.set_visibility(conn, "draft-1", one, "family")

    assert webapp_db.get_photo_file(conn, "draft-1", one) == "draft-1.jpg"
    assert webapp_db.get_photo_file(conn, "draft-1", two) is None
    assert webapp_db.get_photo_file(conn, "plain-1", one) is None
    assert webapp_db.get_photo_file(conn, "no-such-recipe", one) is None
    conn.close()


def test_the_sections_listed_are_the_ones_the_user_can_see(tmp_path):
    conn = webapp_db.init_db(tmp_path / "app.db")
    one = webapp_db.get_or_create_user(conn, "User 1")
    two = webapp_db.get_or_create_user(conn, "User 2")
    webapp_db.create_recipe(conn, recipe("a-1", "A", "Soups"), one)
    webapp_db.create_recipe(conn, recipe("b-1", "B", "Desserts"), two)
    webapp_db.create_recipe(conn, recipe("c-1", "C", "Soups"), two)
    webapp_db.set_visibility(conn, "b-1", two, "family")

    assert webapp_db.list_sections(conn, one) == ["Desserts", "Soups"]
    assert webapp_db.list_sections(conn, two) == ["Desserts", "Soups"]
    assert webapp_db.list_sections(conn, 999) == ["Desserts"]
    conn.close()


# -------------------------
# Deleting and merging recipes
# -------------------------


SPARE: dict = {"title": "x", "meal_type": "x", "content_hash": "x"}


def owned_db(tmp_path, *recipes):
    """A database with these recipes, all contributed by User 1; returns (conn, user id)."""
    full = {
        "author": None,
        "servings": 4,
        "time": {"prep_minutes": None, "cook_minutes": None},
        "ingredients": [
            {
                "raw_text": "1 cup oats",
                "name": "oats",
                "normalized_name": "oats",
                "quantity": 1,
                "unit": "cup",
                "notes": None,
            }
        ],
        "instructions": ["Mix."],
        "tags": [],
        "nutrition": None,
    }
    for r in recipes:
        write_recipe(tmp_path / "json", {**full, **r, "contributor": "User 1"})
    conn = webapp_db.init_db(tmp_path / "app.db")
    webapp_db.import_json_recipes(conn, tmp_path / "json")
    return conn, webapp_db.get_or_create_user(conn, "User 1")


def test_only_the_owner_can_delete_and_the_recipe_stays_deleted_after_an_import(tmp_path):
    conn, owner = owned_db(tmp_path, recipe("soup-1", "Soup"))
    other = webapp_db.get_or_create_user(conn, "User 2")
    webapp_db.set_mark(conn, other, "soup-1", stars=4)

    assert webapp_db.delete_recipe(conn, "soup-1", other) == (False, None)
    assert webapp_db.get_recipe(conn, "soup-1") is not None

    assert webapp_db.delete_recipe(conn, "soup-1", owner) == (True, None)
    assert webapp_db.get_recipe(conn, "soup-1") is None
    assert webapp_db.get_mark(conn, other, "soup-1") is None
    assert webapp_db.delete_recipe(conn, "soup-1", owner) == (False, None)

    assert webapp_db.import_json_recipes(conn, tmp_path / "json") == (0, 0, 1)
    assert webapp_db.get_recipe(conn, "soup-1") is None
    conn.close()


def test_merging_moves_ratings_sources_and_photo_and_removes_the_other(tmp_path):
    keep = recipe("g-1", "Gazpacho", source={"file_path": "a.odt", "file_type": "odt"})
    dup = recipe("g-2", "Gazpacho 2", source={"file_path": "b.odt", "file_type": "odt"})
    dup["notes"] = "Chill it."
    conn, owner = owned_db(tmp_path, keep, dup)
    other = webapp_db.get_or_create_user(conn, "User 2")
    for shared in ("g-1", "g-2"):  # a family member can only rate what is shared
        webapp_db.set_visibility(conn, shared, owner, "family")
    webapp_db.set_mark(conn, other, "g-1", stars=2)  # already rated the kept one
    webapp_db.set_mark(conn, other, "g-2", stars=5)  # its rating of the duplicate is dropped
    webapp_db.set_mark(conn, owner, "g-2", experience="made_often")  # moves over
    conn.execute(
        "UPDATE recipes SET photo_file = 'g-2.jpg', photo_added_at = '2026-12-01' WHERE id = 'g-2'"
    )

    merged_recipe = {
        **(webapp_db.get_recipe(conn, "g-1") or {}),
        "title": "Gazpacho Soup",
        "meal_type": "Lunches",
    }
    merged_recipe["sources"] = [
        {"file_path": "a.odt", "file_type": "odt"},
        {"file_path": "b.odt", "file_type": "odt"},
    ]
    merged_recipe["notes"] = "Chill it."
    assert webapp_db.merge_recipes(conn, "g-1", "g-2", owner, merged_recipe) == (True, None)

    assert webapp_db.get_recipe(conn, "g-2") is None
    merged = webapp_db.get_recipe(conn, "g-1")
    assert merged is not None
    assert [s["file_path"] for s in merged["sources"]] == ["a.odt", "b.odt"]
    assert merged["notes"] == "Chill it."
    assert (merged["title"], merged["meal_type"]) == ("Gazpacho Soup", "Lunches")
    assert webapp_db.list_recipes(conn)[0]["meal_type"] == "Lunches"
    assert (webapp_db.get_mark(conn, other, "g-1") or {})["stars"] == 2
    assert (webapp_db.get_mark(conn, owner, "g-1") or {})["experience"] == "made_often"
    assert webapp_db.get_photo_file(conn, "g-1", owner) == "g-2.jpg"
    moved = webapp_db.list_old_photos(conn, "2026-12-02")  # with the date it was uploaded
    assert [row["id"] for row in moved] == ["g-1"]
    assert webapp_db.import_json_recipes(conn, tmp_path / "json") == (0, 0, 2)  # stays merged
    conn.close()


@pytest.mark.parametrize(
    ("kept", "duplicate", "expected"),
    [
        pytest.param(
            {"stars": 4},
            {"experience": "made_once", "experience_public": True},
            ("made_once", 4, True, False),
            id="the experience fills the gap and stays public",
        ),
        pytest.param(
            {"experience": "made_once", "experience_public": True},
            {"stars": 4},
            ("made_once", 4, True, False),
            id="the stars fill the gap and stay private",
        ),
        pytest.param(
            {"experience": "to_try", "stars": 2, "stars_public": True},
            {"experience": "made_often", "stars": 5, "experience_public": True},
            ("to_try", 2, False, True),
            id="the kept answers and their switches win",
        ),
        pytest.param(
            {"stars": 2},
            {"experience": "made_once", "stars": 5, "stars_public": True},
            ("made_once", 2, False, False),
            id="one conflict and one gap",
        ),
        pytest.param(
            None,
            {"experience": "made_once", "stars": 5, "stars_public": True},
            ("made_once", 5, False, True),
            id="nothing on the kept recipe",
        ),
    ],
)
def test_merging_combines_a_persons_marks_one_answer_at_a_time(tmp_path, kept, duplicate, expected):
    conn, owner = owned_db(tmp_path, recipe("g-1", "Gazpacho"), recipe("g-2", "Gazpacho 2"))
    other = webapp_db.get_or_create_user(conn, "User 2")
    for recipe_id, mark in (("g-1", kept), ("g-2", duplicate)):
        webapp_db.set_visibility(conn, recipe_id, owner, "family")
        if mark:
            assert webapp_db.set_mark(conn, other, recipe_id, **mark)

    merged = webapp_db.get_recipe(conn, "g-1") or {}
    assert webapp_db.merge_recipes(conn, "g-1", "g-2", owner, merged) == (True, None)

    row = conn.execute(
        "SELECT experience, stars, experience_public, stars_public FROM marks WHERE user_id = ?",
        (other,),
    ).fetchall()
    assert [tuple(r) for r in row] == [expected]
    conn.close()


def test_a_photo_the_kept_recipe_does_not_need_is_handed_back_to_delete(tmp_path):
    conn, owner = owned_db(tmp_path, recipe("g-1", "Gazpacho"), recipe("g-2", "Gazpacho 2"))
    conn.execute("UPDATE recipes SET photo_file = 'one.jpg' WHERE id = 'g-1'")
    conn.execute("UPDATE recipes SET photo_file = 'two.jpg' WHERE id = 'g-2'")

    assert webapp_db.merge_recipes(
        conn, "g-1", "g-2", owner, webapp_db.get_recipe(conn, "g-1") or {}
    ) == (True, "two.jpg")
    assert webapp_db.get_photo_file(conn, "g-1", owner) == "one.jpg"
    conn.close()


def test_merging_needs_two_different_recipes_the_user_owns(tmp_path):
    conn, owner = owned_db(tmp_path, recipe("g-1", "Gazpacho"), recipe("g-2", "Gazpacho 2"))
    stranger = webapp_db.get_or_create_user(conn, "User 2")

    assert webapp_db.merge_recipes(conn, "g-1", "g-1", owner, SPARE) == (False, None)
    assert webapp_db.merge_recipes(conn, "g-1", "g-2", stranger, SPARE) == (False, None)
    assert webapp_db.merge_recipes(conn, "g-1", "missing", owner, SPARE) == (False, None)
    assert webapp_db.get_recipe(conn, "g-2") is not None
    assert [r["id"] for r in webapp_db.list_owned_recipes(conn, owner, leave_out="g-1")] == ["g-2"]
    conn.close()


# -------------------------
# Sign-in identities, approval and admin
# -------------------------

POOL = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_example"


def test_a_first_sign_in_creates_an_unapproved_user_who_is_not_an_admin(tmp_path):
    conn = webapp_db.init_db(tmp_path / "app.db")

    user = webapp_db.user_for_identity(conn, POOL, "sub-1", "user1@example.com", "User 1")

    assert (user["name"], user["email"], user["cognito_sub"]) == (
        "User 1",
        "user1@example.com",
        "sub-1",
    )
    assert (user["is_approved"], user["is_admin"]) == (0, 0)
    assert [u["id"] for u in webapp_db.list_pending_users(conn)] == [user["id"]]
    conn.close()


def test_signing_in_again_finds_the_same_user_and_updates_a_changed_email(tmp_path):
    conn = webapp_db.init_db(tmp_path / "app.db")
    first = webapp_db.user_for_identity(conn, POOL, "sub-1", "old@example.com", "User 1")

    again = webapp_db.user_for_identity(conn, POOL, "sub-1", "new@example.com", "Renamed")

    assert again["id"] == first["id"]
    assert (again["name"], again["email"]) == ("User 1", "new@example.com")
    assert len(webapp_db.list_users(conn)) == 1
    conn.close()


def test_the_same_subject_in_another_pool_is_a_different_person(tmp_path):
    conn = webapp_db.init_db(tmp_path / "app.db")
    one = webapp_db.user_for_identity(conn, POOL, "sub-1", "a@example.com")

    other = webapp_db.user_for_identity(conn, POOL + "-other", "sub-1", "a@example.com")

    assert other["id"] != one["id"]
    conn.close()


def test_a_matching_email_never_signs_someone_in_as_an_existing_user(tmp_path):
    conn = webapp_db.init_db(tmp_path / "app.db")
    admin = webapp_db.get_or_create_user(conn, "User 1", is_admin=True)
    conn.execute("UPDATE users SET email = 'user1@example.com' WHERE id = ?", (admin,))
    conn.commit()

    newcomer = webapp_db.user_for_identity(conn, POOL, "sub-9", "user1@example.com", "User 1")

    assert newcomer["id"] != admin
    assert newcomer["name"] == "User 1 2"
    assert (newcomer["is_approved"], newcomer["is_admin"]) == (0, 0)
    conn.close()


def test_a_new_user_without_a_name_is_named_from_their_email(tmp_path):
    conn = webapp_db.init_db(tmp_path / "app.db")

    from_email = webapp_db.user_for_identity(conn, POOL, "sub-1", "cook@example.com")
    no_email = webapp_db.user_for_identity(conn, POOL, "sub-2", "")

    assert from_email["name"] == "cook"
    assert no_email["name"] == "New user"
    conn.close()


def test_an_identity_needs_an_issuer_and_a_subject(tmp_path):
    conn = webapp_db.init_db(tmp_path / "app.db")

    with pytest.raises(ValueError):
        webapp_db.user_for_identity(conn, POOL, "", "a@example.com")
    with pytest.raises(ValueError):
        webapp_db.user_for_identity(conn, "", "sub-1", "a@example.com")
    assert webapp_db.list_users(conn) == []
    conn.close()


def test_two_users_cannot_share_one_identity(tmp_path):
    conn = webapp_db.init_db(tmp_path / "app.db")
    webapp_db.user_for_identity(conn, POOL, "sub-1", "a@example.com")
    other = webapp_db.get_or_create_user(conn, "User 2")

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "UPDATE users SET cognito_issuer = ?, cognito_sub = 'sub-1' WHERE id = ?",
            (POOL, other),
        )
    conn.close()


def test_users_an_admin_adds_are_approved(tmp_path):
    conn = webapp_db.init_db(tmp_path / "app.db")

    user_id = webapp_db.get_or_create_user(conn, "User 1")

    user = webapp_db.get_user(conn, user_id)
    assert user is not None
    assert user["is_approved"] == 1
    assert user["cognito_sub"] is None
    conn.close()


def test_users_from_before_sign_in_become_approved_but_not_linked(tmp_path):
    db_path = tmp_path / "old.db"
    old = sqlite3.connect(db_path)
    old.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE COLLATE NOCASE,
            is_admin INTEGER NOT NULL DEFAULT 0
        );
        INSERT INTO users (name, is_admin) VALUES ('User 1', 1), ('User 2', 0);
        """
    )
    old.commit()
    old.close()

    conn = webapp_db.init_db(db_path)

    users = webapp_db.list_users(conn)
    assert [(u["name"], u["is_admin"], u["is_approved"]) for u in users] == [
        ("User 1", 1, 1),
        ("User 2", 0, 1),
    ]
    assert all(u["cognito_sub"] is None for u in users)
    newcomer = webapp_db.user_for_identity(conn, POOL, "sub-1", "a@example.com")
    assert newcomer["is_approved"] == 0
    conn.close()


def test_approval_and_admin_can_be_set_and_taken_away(tmp_path):
    conn = webapp_db.init_db(tmp_path / "app.db")
    user_id = webapp_db.user_for_identity(conn, POOL, "sub-1", "a@example.com")["id"]

    assert webapp_db.set_approved(conn, user_id, True)
    assert webapp_db.set_admin(conn, user_id, True)
    user = webapp_db.get_user(conn, user_id)
    assert user is not None
    assert (user["is_approved"], user["is_admin"]) == (1, 1)
    assert webapp_db.list_pending_users(conn) == []

    assert webapp_db.set_approved(conn, user_id, False)
    assert webapp_db.set_admin(conn, user_id, False)
    user = webapp_db.get_user(conn, user_id)
    assert user is not None
    assert (user["is_approved"], user["is_admin"]) == (0, 0)
    assert not webapp_db.set_approved(conn, 999, True)
    assert not webapp_db.set_admin(conn, 999, True)
    conn.close()


def test_linking_moves_a_new_sign_in_onto_an_existing_user(tmp_path):
    conn = webapp_db.init_db(tmp_path / "app.db")
    contributor = webapp_db.get_or_create_user(conn, "User 1")
    webapp_db.create_recipe(conn, recipe("a-1", "A"), contributor)
    newcomer = webapp_db.user_for_identity(conn, POOL, "sub-1", "user1@example.com")

    webapp_db.link_identity(conn, newcomer["id"], contributor)

    assert webapp_db.get_user(conn, newcomer["id"]) is None
    again = webapp_db.user_for_identity(conn, POOL, "sub-1", "user1@example.com")
    assert again["id"] == contributor
    assert (again["name"], again["email"], again["is_approved"]) == (
        "User 1",
        "user1@example.com",
        1,
    )
    conn.close()


@pytest.mark.parametrize(
    "case, message",
    [
        ("missing", "no user"),
        ("same", "same user"),
        ("no_identity", "no sign-in"),
        ("target_linked", "already has a sign-in"),
        ("source_in_use", "recipes or marks"),
    ],
)
def test_linking_refuses_what_it_cannot_do_safely(tmp_path, case, message):
    conn = webapp_db.init_db(tmp_path / "app.db")
    plain = webapp_db.get_or_create_user(conn, "User 1")
    linked = webapp_db.user_for_identity(conn, POOL, "sub-1", "a@example.com")["id"]
    other_linked = webapp_db.user_for_identity(conn, POOL, "sub-2", "b@example.com")["id"]
    if case == "source_in_use":
        webapp_db.create_recipe(conn, recipe("a-1", "A"), linked)
    source, target = {
        "missing": (999, plain),
        "same": (linked, linked),
        "no_identity": (plain, linked),
        "target_linked": (linked, other_linked),
        "source_in_use": (linked, plain),
    }[case]

    with pytest.raises(webapp_db.LinkError, match=message):
        webapp_db.link_identity(conn, source, target)

    assert len(webapp_db.list_users(conn)) == 3
    conn.close()
