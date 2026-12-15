import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from astras_recipe_app import webapp, webapp_db


def test_recipe_list_detail_and_unknown_recipe_routes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "webapp.db"
    json_dir = tmp_path / "json"
    recipe_path = json_dir / "Breakfast" / "test-oat-bake.json"
    recipe_path.parent.mkdir(parents=True)
    recipe_path.write_text(
        json.dumps(
            {
                "id": "test-oat-bake",
                "title": "Test Oat Bake",
                "meal_type": "Breakfast",
                "content_hash": "test-oat-bake-hash",
                "source": {"file_path": "fixture.txt", "file_type": "txt"},
                "ingredients": [
                    {"quantity": None, "unit": None, "name": "rolled oats", "notes": None}
                ],
                "instructions": ["Mix the oats."],
            }
        ),
        encoding="utf-8",
    )

    conn = webapp_db.init_db(db_path)
    try:
        assert webapp_db.import_json_recipes(conn, json_dir) == (1, 0, 0)
    finally:
        conn.close()

    monkeypatch.setattr(webapp, "configure_logging", lambda _level: tmp_path / "test.log")
    app = webapp.create_app(config={"logging": {"level": "ERROR"}}, db_path=db_path)

    with TestClient(app) as client:
        root_response = client.get("/", follow_redirects=False)
        assert root_response.status_code == 307
        assert root_response.headers["location"] == "/recipes"

        list_response = client.get("/recipes")
        assert list_response.status_code == 200
        assert "Test Oat Bake" in list_response.text
        assert 'href="/recipes/test-oat-bake"' in list_response.text

        detail_response = client.get("/recipes/test-oat-bake")
        assert detail_response.status_code == 200
        assert "Test Oat Bake" in detail_response.text
        assert "rolled oats" in detail_response.text
        assert "Mix the oats." in detail_response.text
        assert "Nutrition information not available." in detail_response.text

        missing_response = client.get("/recipes/unknown-recipe")
        assert missing_response.status_code == 404
        assert missing_response.json() == {"detail": "Recipe not found"}
