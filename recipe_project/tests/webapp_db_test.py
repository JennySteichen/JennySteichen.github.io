"""
Tests for the web app's SQLite layer (webapp_db.py).

Run from recipe_project/:  python -m pytest
"""

import json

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
