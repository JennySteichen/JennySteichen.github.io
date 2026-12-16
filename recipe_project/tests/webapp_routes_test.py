import json
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from astras_recipe_app import webapp, webapp_db


def recipe_json(recipe_id: str, title: str, contributor: str) -> dict:
    return {
        "id": recipe_id,
        "title": title,
        "meal_type": "Breakfast",
        "contributor": contributor,
        "content_hash": f"{recipe_id}-hash",
        "source": {"file_path": "fixture.txt", "file_type": "txt"},
        "ingredients": [{"quantity": None, "unit": None, "name": "rolled oats", "notes": None}],
        "instructions": ["Mix the oats."],
    }


@contextmanager
def running_app(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    recipes: list[dict],
    auth_mode: str | None = "dev",
) -> Generator[tuple[TestClient, Path]]:
    """The app on a database holding `recipes`, as a test client, and the database path."""
    db_path = tmp_path / "webapp.db"
    json_dir = tmp_path / "json" / "Breakfast"
    json_dir.mkdir(parents=True)
    for recipe in recipes:
        (json_dir / f"{recipe['id']}.json").write_text(json.dumps(recipe), encoding="utf-8")

    conn = webapp_db.init_db(db_path)
    try:
        webapp_db.import_json_recipes(conn, tmp_path / "json")
    finally:
        conn.close()

    monkeypatch.setattr(webapp, "configure_logging_from_config", lambda _config: None)
    config: dict = {"logging": {"level": "ERROR"}}
    if auth_mode:
        config["auth"] = {"mode": auth_mode}
    app = webapp.create_app(config=config, db_path=db_path)
    with TestClient(app) as client:
        yield client, db_path


def sign_in(client: TestClient, db_path: Path, name: str):
    conn = webapp_db.init_db(db_path)
    try:
        user_id = webapp_db.get_or_create_user(conn, name)
    finally:
        conn.close()
    return client.post("/login", content=f"user_id={user_id}", follow_redirects=False)


def share(db_path: Path, recipe_id: str, owner: str) -> None:
    conn = webapp_db.init_db(db_path)
    try:
        webapp_db.set_visibility(
            conn, recipe_id, webapp_db.get_or_create_user(conn, owner), "family"
        )
    finally:
        conn.close()


def test_recipe_list_detail_and_unknown_recipe_routes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [recipe_json("test-oat-bake", "Test Oat Bake", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 1")

        root_response = client.get("/", follow_redirects=False)
        assert root_response.status_code == 307
        assert root_response.headers["location"] == "/recipes"

        list_response = client.get("/recipes")
        assert list_response.status_code == 200
        assert "Test Oat Bake" in list_response.text
        assert 'href="/recipes/test-oat-bake"' in list_response.text
        assert "Signed in as User 1" in list_response.text

        detail_response = client.get("/recipes/test-oat-bake")
        assert detail_response.status_code == 200
        assert "Test Oat Bake" in detail_response.text
        assert "rolled oats" in detail_response.text
        assert "Mix the oats." in detail_response.text
        assert "Nutrition information not available." in detail_response.text

        missing_response = client.get("/recipes/unknown-recipe")
        assert missing_response.status_code == 404
        assert missing_response.json() == {"detail": "Recipe not found"}


@pytest.mark.parametrize("path", ["/recipes", "/recipes/test-oat-bake"])
def test_nobody_signed_in_is_sent_to_the_login_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    recipes = [recipe_json("test-oat-bake", "Test Oat Bake", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, _):
        response = client.get(path, follow_redirects=False)

        assert response.status_code == 303
        assert response.headers["location"] == "/login"


def test_a_private_recipe_is_hidden_from_everyone_but_its_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [
        recipe_json("soup-1", "Lentil Soup", "User 1"),
        recipe_json("stew-1", "Bean Stew", "User 2"),
    ]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 2")

        listing = client.get("/recipes").text
        assert "Bean Stew" in listing
        assert "Lentil Soup" not in listing
        hidden = client.get("/recipes/soup-1")
        assert hidden.status_code == 404
        assert hidden.json() == {"detail": "Recipe not found"}


def test_a_shared_recipe_shows_for_other_users(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        share(db_path, "soup-1", "User 1")
        sign_in(client, db_path, "User 2")

        assert "Lentil Soup" in client.get("/recipes").text
        assert client.get("/recipes/soup-1").status_code == 200


def test_the_login_page_lists_the_users_and_signing_out_ends_the_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        page = client.get("/login")
        assert page.status_code == 200
        assert "User 1" in page.text

        signed_in = sign_in(client, db_path, "User 1")
        assert signed_in.status_code == 303
        assert signed_in.headers["location"] == "/recipes"
        assert client.get("/recipes", follow_redirects=False).status_code == 200

        out = client.post("/logout", follow_redirects=False)
        assert out.headers["location"] == "/login"
        assert client.get("/recipes", follow_redirects=False).status_code == 303


@pytest.mark.parametrize("body", ["", "user_id=abc", "user_id=999", "other=1"])
def test_signing_in_as_nobody_or_an_unknown_user_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str
) -> None:
    recipes = [recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, _):
        response = client.post("/login", content=body, follow_redirects=False)

        assert response.status_code == 400
        assert client.get("/recipes", follow_redirects=False).status_code == 303


@pytest.mark.parametrize("auth_mode", [None, "cognito"])
def test_without_dev_mode_nobody_can_sign_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, auth_mode: str | None
) -> None:
    recipes = [recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes, auth_mode) as (client, db_path):
        page = client.get("/login")
        assert "not set up" in page.text
        assert "User 1" not in page.text

        response = sign_in(client, db_path, "User 1")
        assert response.status_code == 403
        assert client.get("/recipes", follow_redirects=False).status_code == 303


def test_an_empty_user_list_says_how_to_add_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with running_app(tmp_path, monkeypatch, []) as (client, _):
        assert "manage_users add" in client.get("/login").text


def test_a_forged_session_cookie_is_not_a_sign_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 1")
        client.cookies.clear()
        client.cookies.set("recipe_session", "1.not-a-real-signature")

        assert client.get("/recipes", follow_redirects=False).status_code == 303
