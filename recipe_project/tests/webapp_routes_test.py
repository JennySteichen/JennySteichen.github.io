import html
import json
from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from astras_recipe_app import photo_queue, webapp, webapp_db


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
    tesseract: str | None = None,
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
    config: dict = {"logging": {"level": "ERROR"}, "auth": {"mode": "dev"}}
    if tesseract:
        config["paths"] = {"tesseract": tesseract}
    app = webapp.create_app(config=config, db_path=db_path, env={})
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


# -------------------------
# The share button
# -------------------------


def test_the_owner_shares_and_unshares_a_recipe_with_one_button(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 1")
        page = client.get("/recipes/soup-1").text
        assert "Only you can see this recipe" in page
        assert "Share with the family" in page
        assert "Private</span>" in client.get("/recipes").text

        shared = client.post(
            "/recipes/soup-1/visibility", content="visibility=family", follow_redirects=False
        )
        assert shared.status_code == 303
        assert shared.headers["location"] == "/recipes/soup-1"
        page = client.get("/recipes/soup-1").text
        assert "Everyone in the family can see this recipe" in page
        assert "Make private" in page
        assert "Private</span>" not in client.get("/recipes").text

        sign_in(client, db_path, "User 2")
        assert "Lentil Soup" in client.get("/recipes").text

        sign_in(client, db_path, "User 1")
        client.post("/recipes/soup-1/visibility", content="visibility=private")
        sign_in(client, db_path, "User 2")
        assert client.get("/recipes/soup-1").status_code == 404


def test_a_user_who_can_see_a_shared_recipe_has_no_share_button(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        share(db_path, "soup-1", "User 1")
        sign_in(client, db_path, "User 2")

        page = client.get("/recipes/soup-1").text
        assert "Shared by User 1" in page
        assert "Make private" not in page
        assert "Share with the family" not in page

        refused = client.post("/recipes/soup-1/visibility", content="visibility=private")
        assert refused.status_code == 403
        sign_in(client, db_path, "User 1")
        assert client.get("/recipes/soup-1").status_code == 200


def test_changing_the_sharing_of_a_recipe_you_cannot_see_is_a_404(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 2")

        response = client.post("/recipes/soup-1/visibility", content="visibility=family")

        assert response.status_code == 404
        sign_in(client, db_path, "User 1")
        assert "Private</span>" in client.get("/recipes").text


@pytest.mark.parametrize("body", ["", "visibility=public", "other=family"])
def test_an_unknown_sharing_setting_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str
) -> None:
    recipes = [recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 1")

        assert client.post("/recipes/soup-1/visibility", content=body).status_code == 400


def test_nobody_signed_in_cannot_change_sharing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, _):
        response = client.post(
            "/recipes/soup-1/visibility", content="visibility=family", follow_redirects=False
        )

        assert response.status_code == 303
        assert response.headers["location"] == "/login"


# -------------------------
# Error pages
# -------------------------

BROWSER = {"accept": "text/html,application/xhtml+xml"}


def test_a_browser_gets_a_readable_page_for_a_recipe_it_cannot_see(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 2")

        for path in ("/recipes/soup-1", "/recipes/no-such-recipe"):
            response = client.get(path, headers=BROWSER)

            assert response.status_code == 404
            assert response.headers["content-type"].startswith("text/html")
            assert "Recipe not found" in response.text
            assert "may not be shared with you" in response.text
            assert 'href="/recipes"' in response.text
            assert "{" not in response.text.split("<body>")[1]


def test_a_browser_gets_a_page_for_an_unknown_address_and_a_refused_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        share(db_path, "soup-1", "User 1")
        sign_in(client, db_path, "User 2")

        unknown = client.get("/nowhere", headers=BROWSER)
        assert (unknown.status_code, "Page not found" in unknown.text) == (404, True)

        refused = client.post(
            "/recipes/soup-1/visibility", content="visibility=private", headers=BROWSER
        )
        assert refused.status_code == 403
        assert "Only the owner of a recipe can do that." in refused.text

        bad = client.post("/recipes/soup-1/visibility", content="x=1", headers=BROWSER)
        assert bad.status_code == 403  # a non-owner is refused before the setting is read


def test_other_clients_still_get_the_short_json_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with running_app(tmp_path, monkeypatch, []) as (client, db_path):
        sign_in(client, db_path, "User 1")

        response = client.get("/recipes/no-such-recipe")

        assert response.json() == {"detail": "Recipe not found"}


# -------------------------
# Experience and stars
# -------------------------


def mark(client: TestClient, recipe_id: str, body: str):
    return client.post(f"/recipes/{recipe_id}/mark", content=body, follow_redirects=False)


def test_the_contributor_chooses_an_experience_and_everyone_sees_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 1")
        page = client.get("/recipes/soup-1").text
        assert "Your rating" in page
        assert "Someone else made it" in page
        assert 'name="stars"' in page  # their own stars, private unless they show them

        saved = mark(client, "soup-1", "experience=made_often")
        assert saved.status_code == 303
        assert saved.headers["location"] == "/recipes/soup-1"
        assert '<option value="made_often" selected>' in client.get("/recipes/soup-1").text

        share(db_path, "soup-1", "User 1")
        sign_in(client, db_path, "User 2")
        page = client.get("/recipes/soup-1").text
        assert "Shared by User 1 (Made many times)" in page
        assert "What the family says" not in page  # the contributor is not listed again


def test_someone_elses_marks_are_private_until_they_tick_the_boxes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        share(db_path, "soup-1", "User 1")
        sign_in(client, db_path, "User 2")
        page = client.get("/recipes/soup-1").text
        assert 'name="stars"' in page
        assert "Someone else made it" not in page  # the contributor's choice

        mark(client, "soup-1", "experience=made_once&stars=5")
        own_page = client.get("/recipes/soup-1").text
        assert '<option value="5" selected>' in own_page
        assert "What the family says" not in own_page
        sign_in(client, db_path, "User 1")
        assert "What the family says" not in client.get("/recipes/soup-1").text

        sign_in(client, db_path, "User 2")
        mark(client, "soup-1", "experience=made_once&stars=5&stars_public=on")
        sign_in(client, db_path, "User 1")
        page = client.get("/recipes/soup-1").text
        assert "What the family says" in page
        assert "User 2</strong>" in page
        assert "\u2605\u2605\u2605\u2605\u2605" in page
        assert "Shared by" not in page  # User 1 owns it
        family = page.split("What the family says")[1].split("</section>")[0]
        assert "Made once" not in family  # the experience stayed private


def test_the_list_shows_my_stars_and_filters_by_my_marks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [
        recipe_json("soup-1", "Lentil Soup", "User 1"),
        recipe_json("stew-1", "Bean Stew", "User 1"),
    ]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        share(db_path, "soup-1", "User 1")
        share(db_path, "stew-1", "User 1")
        sign_in(client, db_path, "User 2")
        mark(client, "soup-1", "experience=made_often&stars=5")
        mark(client, "stew-1", "experience=to_try")

        everything = client.get("/recipes").text
        assert "Lentil Soup" in everything
        assert "Bean Stew" in everything
        assert "\u2605\u2605\u2605\u2605\u2605" in everything

        five = client.get("/recipes?show=stars5").text
        assert "Lentil Soup" in five
        assert "Bean Stew" not in five
        assert 'class="active"' in five
        assert "Bean Stew" in client.get("/recipes?show=want_to_try").text
        assert "Lentil Soup" in client.get("/recipes?show=made_often").text

        sign_in(client, db_path, "User 1")
        nothing = client.get("/recipes?show=stars5").text
        assert "Lentil Soup" not in nothing
        assert "Nothing here yet" in nothing


def test_the_list_has_add_buttons_and_closed_categories_that_a_filter_opens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    drink = {**recipe_json("tea-1", "Mint Tea", "User 1"), "meal_type": "Beverages"}
    recipes = [drink, recipe_json("oats-1", "Oat Bake", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 1")
        mark(client, "tea-1", "experience=made_often")

        page = client.get("/recipes").text
        buttons = page.split('<nav class="add"')[1].split("</nav>")[0]
        assert 'href="/recipes/new"' in buttons
        assert 'href="/recipes/from-text"' in buttons
        assert page.count("<details>") == 2
        assert "Beverages <small>(1)</small>" in page

        filtered = client.get("/recipes?show=made_often").text
        assert filtered.count("<details open>") == 1
        assert "Mint Tea" in filtered


def test_the_recipe_page_shows_a_worked_out_keto_tag_that_is_not_saved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    low = {
        **recipe_json("walnuts-1", "Spiced Walnuts", "User 1"),
        "ingredients": [{"raw_text": "walnuts", "name": "walnuts", "quantity": None, "unit": None}],
        "tags": ["vegetarian"],
        "nutrition": {
            "status": "stated",
            "basis": "serving",
            "basis_label": None,
            "servings": None,
            "amounts": {"net_carbs_g": 3.0},
            "method": "Stated in the recipe",
            "excluded_ingredients": [],
            "unmatched_ingredients": [],
        },
    }
    with running_app(tmp_path, monkeypatch, [low]) as (client, db_path):
        sign_in(client, db_path, "User 1")

        assert "vegetarian, keto" in client.get("/recipes/walnuts-1").text
        form = client.get("/recipes/walnuts-1/edit").text
        assert 'name="tags" value="vegetarian"' in form


def test_an_unknown_list_filter_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with running_app(tmp_path, monkeypatch, []) as (client, db_path):
        sign_in(client, db_path, "User 1")

        assert client.get("/recipes?show=everything").status_code == 400


def test_clearing_both_fields_removes_the_mark(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        share(db_path, "soup-1", "User 1")
        sign_in(client, db_path, "User 2")
        mark(client, "soup-1", "experience=made_once&stars=4")

        mark(client, "soup-1", "experience=&stars=")

        assert "selected" not in client.get("/recipes/soup-1").text.split("Your rating")[1][:900]
        assert "\u2605" not in client.get("/recipes").text


@pytest.mark.parametrize(
    "body", ["experience=great", "stars=9", "stars=abc", "experience=recommended&stars=3"]
)
def test_a_rating_the_form_would_not_send_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str
) -> None:
    recipes = [recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        share(db_path, "soup-1", "User 1")
        sign_in(client, db_path, "User 2")

        assert mark(client, "soup-1", body).status_code == 400


def test_the_contributors_stars_are_private_until_they_show_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        share(db_path, "soup-1", "User 1")
        sign_in(client, db_path, "User 1")

        assert mark(client, "soup-1", "stars=5").status_code == 303
        assert '<option value="5" selected>' in client.get("/recipes/soup-1").text
        assert "Lentil Soup" in client.get("/recipes?show=stars5").text  # the tester's case
        sign_in(client, db_path, "User 2")
        assert "What the family says" not in client.get("/recipes/soup-1").text

        sign_in(client, db_path, "User 1")
        mark(client, "soup-1", "stars=5&stars_public=on")
        sign_in(client, db_path, "User 2")
        page = client.get("/recipes/soup-1").text
        assert "What the family says" in page
        assert "<strong>User 1</strong> (shared it)" in page


def test_marking_a_recipe_you_cannot_see_is_a_404_and_needs_a_sign_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        assert mark(client, "soup-1", "experience=made_once").headers["location"] == "/login"

        sign_in(client, db_path, "User 2")
        assert mark(client, "soup-1", "experience=made_once").status_code == 404
        assert mark(client, "no-such-recipe", "experience=made_once").status_code == 404


def test_the_page_order_and_the_rating_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        share(db_path, "soup-1", "User 1")
        sign_in(client, db_path, "User 2")
        mark(client, "soup-1", "experience=made_once&stars=5&stars_public=on")
        sign_in(client, db_path, "User 3")
        mark(client, "soup-1", "stars=4&stars_public=on")

        page = client.get("/recipes/soup-1").text

        order = [
            page.index("<h2>Ingredients"),
            page.index("<h2>Directions"),
            page.index("What the family says"),
            page.index("<h2>Nutrition"),
            page.index("<h2>Your rating"),  # in the box beside the recipe; after it on a phone
        ]
        assert order == sorted(order)
        assert "Source files" not in page
        assert "How well do you know this recipe?" in page
        assert "Only you see" not in page  # no explanation under the rating rows
        assert page.count('class="mark-row"') == 2  # experience and stars, one line each


def test_the_contributor_chooses_stars_but_not_whether_their_experience_shows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 1")

        rating = client.get("/recipes/soup-1").text.split("<h2>Your rating")[1]

        assert rating.count('class="mark-row"') == 2
        assert "Show my stars to the family" in rating
        assert "Show this to the family" not in rating  # always shown


# -------------------------
# Print and the copyright note
# -------------------------


def test_the_recipe_page_has_one_print_button_and_hides_the_app_when_printed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 1")

        page = client.get("/recipes/soup-1").text

        assert "data-print" in page
        assert 'src="/static/print.js"' in page
        assert "window.print()" in client.get("/static/print.js").text
        assert page.index(">Edit</a>") < page.index(">Merge</a>") < page.index("Print/Save PDF")
        assert "@media print" in page
        for part in ("top-links", "side"):
            assert f"no-print {part}" in page or f"{part} no-print" in page


def test_every_page_carries_the_copyright_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        pages = [client.get("/login").text, client.get("/nowhere", headers=BROWSER).text]
        sign_in(client, db_path, "User 1")
        pages += [client.get("/recipes").text, client.get("/recipes/soup-1").text]

        for page in pages:
            assert "outside the family" in page
            assert "protected by copyright" in page


# -------------------------
# The edit form
# -------------------------


def full_recipe_json(recipe_id: str, title: str, contributor: str) -> dict:
    """A recipe that fits the schema, so it can be edited."""
    return {
        "id": recipe_id,
        "title": title,
        "author": None,
        "contributor": contributor,
        "meal_type": "Breakfast",
        "source": {"file_path": "fixture.txt", "file_type": "txt"},
        "content_hash": f"{recipe_id}-hash",
        "servings": 4,
        "time": {"prep_minutes": None, "cook_minutes": None},
        "ingredients": [
            {
                "raw_text": "1 cup rolled oats",
                "name": "rolled oats",
                "normalized_name": "rolled oats",
                "quantity": 1,
                "unit": "cup",
                "notes": None,
            }
        ],
        "instructions": ["Mix the oats."],
        "tags": ["vegetarian"],
        "nutrition": None,
    }


def edit_body(**changes: str) -> str:
    from urllib.parse import urlencode

    fields = {
        "title": "Lentil Soup",
        "servings": "4",
        "prep_minutes": "",
        "cook_minutes": "",
        "tags": "vegetarian",
        "ingredients": "1 cup rolled oats",
        "instructions": "Mix the oats.",
        "notes": "",
    }
    return urlencode({**fields, **changes})


def save(client: TestClient, recipe_id: str, **changes: str):
    return client.post(
        f"/recipes/{recipe_id}/edit", content=edit_body(**changes), follow_redirects=False
    )


def test_the_owner_opens_the_edit_form_filled_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [full_recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 1")
        assert 'href="/recipes/soup-1/edit"' in client.get("/recipes/soup-1").text

        page = client.get("/recipes/soup-1/edit")

        assert page.status_code == 200
        assert 'value="Lentil Soup"' in page.text
        assert "1 cup rolled oats" in page.text
        assert "Mix the oats." in page.text
        assert "A few things to check" not in page.text


def test_the_owner_can_download_the_recipe_as_stored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [full_recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 1")
        assert 'href="/recipes/soup-1/json"' in client.get("/recipes/soup-1").text

        response = client.get("/recipes/soup-1/json")

        assert response.json() == recipes[0]
        assert response.headers["content-disposition"].startswith("attachment")
        assert "soup-1.json" in response.headers["content-disposition"]

        share(db_path, "soup-1", "User 1")
        sign_in(client, db_path, "User 2")
        assert 'href="/recipes/soup-1/json"' not in client.get("/recipes/soup-1").text
        assert client.get("/recipes/soup-1/json").status_code == 403


def test_the_owner_can_type_in_the_nutrition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [full_recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 1")
        assert "/recipes/soup-1/edit#nutrition" in client.get("/recipes/soup-1").text

        refused = save(client, "soup-1", nutrition_calories_kcal="lots")
        assert refused.status_code == 422
        assert "Each nutrition amount should be a number" in refused.text
        assert 'value="lots"' in refused.text

        save(client, "soup-1", nutrition_basis="serving", nutrition_calories_kcal="150.5")

        page = client.get("/recipes/soup-1").text
        assert "Per serving" in page
        assert "<td>150.5</td>" in page
        assert "Entered by hand." in page
        form = client.get("/recipes/soup-1/edit").text
        assert 'name="nutrition_calories_kcal" value="150.5"' in form


def test_a_new_recipe_can_have_nutrition(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with running_app(tmp_path, monkeypatch, []) as (client, db_path):
        sign_in(client, db_path, "User 1")
        assert '<option value="serving" selected>' in client.get("/recipes/new").text

        body = edit_body(meal_type="Other", nutrition_basis="recipe", nutrition_protein_g="20")
        response = client.post("/recipes/new", content=body, follow_redirects=False)

        page = client.get(response.headers["location"]).text
        assert "Per recipe" in page
        assert "<td>20 g</td>" in page


def test_only_the_owner_can_edit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    recipes = [full_recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 2")
        assert client.get("/recipes/soup-1/edit").status_code == 404
        assert save(client, "soup-1", title="Mine now").status_code == 404

        share(db_path, "soup-1", "User 1")
        assert 'href="/recipes/soup-1/edit"' not in client.get("/recipes/soup-1").text
        assert client.get("/recipes/soup-1/edit").status_code == 403
        assert save(client, "soup-1", title="Mine now").status_code == 403

        sign_in(client, db_path, "User 1")
        assert "Mine now" not in client.get("/recipes").text


def test_editing_needs_a_sign_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    recipes = [full_recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, _):
        assert client.get("/recipes/soup-1/edit", follow_redirects=False).status_code == 303
        assert save(client, "soup-1").headers["location"] == "/login"


def test_a_saved_edit_shows_on_the_recipe_and_in_the_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [full_recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 1")

        response = save(
            client,
            "soup-1",
            title="Red Lentil Soup",
            ingredients="1 cup red lentils\n2 cups water",
            instructions="Simmer.\nServe.",
            notes="Add lemon.\nLess salt.",
        )

        assert response.status_code == 303
        assert response.headers["location"] == "/recipes/soup-1?saved=1"
        page = client.get(response.headers["location"]).text
        assert "Saved." in page
        assert "Red Lentil Soup" in page
        assert "red lentils" in page
        assert "Simmer." in page
        assert "Notes" in page
        assert "Add lemon." in page
        assert "Red Lentil Soup" in client.get("/recipes").text
        assert "Lentil Soup</a>" not in client.get("/recipes").text.replace("Red Lentil Soup", "")


def test_a_recipe_missing_its_title_or_ingredients_is_not_saved_and_says_what_to_fix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [full_recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 1")

        response = save(client, "soup-1", title="", ingredients="", notes="keep my notes")

        assert response.status_code == 422
        assert "can't be saved yet" in response.text
        assert "Every recipe needs a title." in response.text
        assert "Add at least one ingredient" in response.text
        assert "keep my notes" in response.text  # what was typed is not lost
        assert "Lentil Soup" in client.get("/recipes").text
        assert "keep my notes" not in client.get("/recipes/soup-1").text


def test_saving_always_returns_to_the_recipe_and_says_what_looks_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [full_recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 1")

        response = save(client, "soup-1", title="Soups:", instructions="", servings="")

        assert response.status_code == 303  # never left on the edit form
        assert response.headers["location"] == "/recipes/soup-1?saved=1"
        page = client.get(response.headers["location"]).text
        assert "Saved." in page
        assert "A few things to check" in page
        assert "ends with a colon" in page
        assert "no steps yet" in page
        assert "Servings are missing" not in page  # servings are always optional
        assert 'href="/recipes/soup-1/edit"' in page
        assert "Soups:" in client.get("/recipes").text

        reopened = client.get("/recipes/soup-1/edit").text
        assert "A few things to check:" in reopened
        assert "Saved." not in reopened


def test_a_clean_save_says_saved_and_nothing_else_and_only_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [full_recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 1")

        page = client.get(save(client, "soup-1").headers["location"]).text

        assert "<strong>Saved.</strong>" in page
        assert "A few things to check" not in page
        assert "Saved." not in client.get("/recipes/soup-1").text  # not on later visits


def test_the_saved_note_is_only_for_the_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [full_recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        share(db_path, "soup-1", "User 1")
        sign_in(client, db_path, "User 2")

        assert "Saved." not in client.get("/recipes/soup-1?saved=1").text


def test_editing_a_recipe_keeps_its_ratings_and_sharing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [full_recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        share(db_path, "soup-1", "User 1")
        sign_in(client, db_path, "User 2")
        mark(client, "soup-1", "stars=5&stars_public=on")
        sign_in(client, db_path, "User 1")

        save(client, "soup-1", title="Red Lentil Soup")

        sign_in(client, db_path, "User 2")
        page = client.get("/recipes/soup-1").text
        assert "Red Lentil Soup" in page
        assert "\u2605\u2605\u2605\u2605\u2605" in page
        assert "Shared by User 1" in page


# -------------------------
# Photo upload
# -------------------------

PHOTO_TEXT = (
    "Homemade Cocoa\nIngredients\n2 cups milk\n2 Tbsp cocoa powder\nInstructions\n1) Heat the milk."
)


def photo_bytes(image_format: str = "JPEG") -> bytes:
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (120, 80), "white").save(buffer, image_format)
    return buffer.getvalue()


KEPT_JPEG = b"\xff\xd8\xff the cleaned-up copy"


@pytest.fixture
def fake_ocr(monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    """A reader that returns PHOTO_TEXT, and records which Tesseract it was given."""
    seen: list[str | None] = []

    def reader(
        photos: list[bytes], tesseract_cmd: str | None = None
    ) -> webapp.recipe_photo.PhotoText:
        seen.append(tesseract_cmd)
        return webapp.recipe_photo.PhotoText(PHOTO_TEXT, KEPT_JPEG)

    monkeypatch.setattr(webapp.recipe_photo, "read_photos", reader)
    return seen


def upload(client: TestClient, data: bytes | None = None, name: str = "page.jpg", **form: str):
    files = {"photo": (name, data if data is not None else photo_bytes(), "image/jpeg")}
    return client.post("/upload", files=files, data=form, follow_redirects=False)


def test_the_upload_page_asks_for_a_photo_and_carries_the_copyright_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [full_recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        assert client.get("/upload", follow_redirects=False).headers["location"] == "/login"
        sign_in(client, db_path, "User 1")

        page = client.get("/upload").text

        assert 'type="file"' in page
        assert 'enctype="multipart/form-data"' in page
        assert "protected by copyright" in page
        assert '<option value="Other"' in page
        assert '<option value="Breakfasts"' in page
        assert "/upload" in client.get("/recipes").text


def test_an_uploaded_photo_becomes_a_private_draft_opened_beside_its_photo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_ocr: list[str | None]
) -> None:
    with running_app(tmp_path, monkeypatch, [], tesseract="C:/tools/tesseract.exe") as (
        client,
        db_path,
    ):
        sign_in(client, db_path, "User 1")

        response = upload(client, section="Other")

        assert response.status_code == 303
        location = response.headers["location"]
        assert location.startswith("/recipes/homemade-cocoa-")
        assert location.endswith("/edit?new=photo")
        assert fake_ocr == ["C:/tools/tesseract.exe"]

        recipe_id = location.split("/")[2]
        assert (db_path.parent / "uploads" / f"{recipe_id}.jpg").is_file()
        page = client.get(location).text
        assert "We read this from your photo" in page
        assert 'value="Homemade Cocoa"' in page
        assert "2 cups milk" in page
        assert f'src="/recipes/{recipe_id}/photo"' in page

        listing = client.get("/recipes").text
        assert "Homemade Cocoa" in listing
        assert "Private</span>" in listing
        detail = client.get(f"/recipes/{recipe_id}").text
        assert "Only you can see this recipe" in detail
        assert "Shared by" not in detail


def test_a_draft_from_a_page_shows_its_title_and_which_amounts_to_fill_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = webapp.recipe_photo.PhotoText(
        "A warm drink.\n\nHot Cocoa\n\n2 cups milk\n¥, cup cocoa", KEPT_JPEG, "Hot Cocoa"
    )
    monkeypatch.setattr(webapp.recipe_photo, "read_photos", lambda photos, command=None: page)
    with running_app(tmp_path, monkeypatch, []) as (client, db_path):
        sign_in(client, db_path, "User 1")

        form = client.get(upload(client).headers["location"]).text

        assert 'value="Hot Cocoa"' in form
        assert "? cup cocoa" in form
        assert "be read from the photo show as ?" in form


def test_two_pages_are_read_in_order_and_wait_less_for_their_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[list[bytes]] = []
    turns: list[float] = []

    def reader(photos: list[bytes], command: str | None = None) -> webapp.recipe_photo.PhotoText:
        seen.append(photos)
        return webapp.recipe_photo.PhotoText(PHOTO_TEXT, KEPT_JPEG)

    class CountingQueue(photo_queue.PhotoQueue):
        def turn(self, user_id: int, longer_reading: float = 0.0):  # type: ignore[override]
            turns.append(longer_reading)
            return super().turn(user_id, longer_reading)

    monkeypatch.setattr(webapp.recipe_photo, "read_photos", reader)
    with running_app(tmp_path, monkeypatch, []) as (client, db_path):
        sign_in(client, db_path, "User 1")
        cast(FastAPI, client.app).state.photo_queue = CountingQueue()
        first, second = photo_bytes(), photo_bytes("PNG")
        files = [("photo", ("one.jpg", first, "image/jpeg")), ("photo2", ("two.png", second))]

        response = client.post("/upload", files=files, follow_redirects=False)
        alone = upload(client)  # the second box left empty, as a browser sends it
        empty = ("photo2", ("", b"", "application/octet-stream"))
        client.post("/upload", files=[("photo", ("a.jpg", first)), empty])

        assert response.headers["location"].endswith("/edit?new=photo")
        assert alone.status_code == 303
        assert seen == [[first, second], [first], [first]]
        assert turns == [webapp.recipe_photo.HELPER_SECONDS, 0.0, 0.0]

        refused = client.post("/upload", files=[files[0], ("photo2", ("x.pdf", b"%PDF-1.7"))])
        assert refused.status_code == 400
        assert "Page 2: That file isn&#39;t a photo" in refused.text


def test_only_the_owner_can_see_the_photo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_ocr: list[str | None]
) -> None:
    with running_app(tmp_path, monkeypatch, []) as (client, db_path):
        sign_in(client, db_path, "User 1")
        recipe_id = upload(client).headers["location"].split("/")[2]

        mine = client.get(f"/recipes/{recipe_id}/photo")
        assert mine.status_code == 200
        assert mine.headers["content-type"] == "image/jpeg"
        assert mine.content == KEPT_JPEG  # not the file that was sent

        share(db_path, recipe_id, "User 1")
        sign_in(client, db_path, "User 2")
        assert client.get(f"/recipes/{recipe_id}").status_code == 200  # the recipe is shared
        assert client.get(f"/recipes/{recipe_id}/photo").status_code == 404  # the photo is not
        assert client.get("/recipes/no-such-recipe/photo").status_code == 404


def test_a_missing_photo_file_is_a_404_not_a_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_ocr: list[str | None]
) -> None:
    with running_app(tmp_path, monkeypatch, []) as (client, db_path):
        sign_in(client, db_path, "User 1")
        recipe_id = upload(client).headers["location"].split("/")[2]
        (db_path.parent / "uploads" / f"{recipe_id}.jpg").unlink()

        assert client.get(f"/recipes/{recipe_id}/photo").status_code == 404


def test_the_chosen_section_is_used_and_an_unknown_one_is_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_ocr: list[str | None]
) -> None:
    recipes = [full_recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 1")

        chosen = upload(client, section="Breakfasts").headers["location"].split("/")[2]
        invented = upload(client, section="<script>x</script>").headers["location"].split("/")[2]

        conn = webapp_db.init_db(db_path)
        try:
            sections = {
                row["id"]: row["meal_type"]
                for row in conn.execute("SELECT id, meal_type FROM recipes")
            }
        finally:
            conn.close()
        assert sections[chosen] == "Breakfasts"
        assert sections[invented] == "Other"


@pytest.mark.parametrize(
    "data, name, message",
    [
        (b"%PDF-1.7 not a photo", "recipe.pdf", "isn't a photo"),
        (b"", "empty.jpg", "Choose a photo first"),
    ],
)
def test_a_file_that_is_not_a_photo_is_refused_and_nothing_is_saved(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_ocr: list[str | None],
    data: bytes,
    name: str,
    message: str,
) -> None:
    with running_app(tmp_path, monkeypatch, []) as (client, db_path):
        sign_in(client, db_path, "User 1")

        response = upload(client, data, name)

        assert response.status_code == 400
        assert message in html.unescape(response.text)
        assert "Read the photo" in response.text  # the form is back, ready to try again
        assert "Homemade Cocoa" not in client.get("/recipes").text
        assert not (db_path.parent / "uploads").exists()


def test_a_form_sent_without_a_photo_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_ocr: list[str | None]
) -> None:
    with running_app(tmp_path, monkeypatch, []) as (client, db_path):
        sign_in(client, db_path, "User 1")

        response = client.post("/upload", data={"section": "Other"}, follow_redirects=False)

        assert response.status_code == 400
        assert "Choose a photo first." in response.text


def test_a_photo_that_cannot_be_read_says_why(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_reader(photos: list[bytes], tesseract_cmd: str | None = None) -> None:
        raise webapp.recipe_photo.PhotoError("Reading photos isn't set up on this computer.")

    monkeypatch.setattr(webapp.recipe_photo, "read_photos", no_reader)
    with running_app(tmp_path, monkeypatch, []) as (client, db_path):
        sign_in(client, db_path, "User 1")

        response = upload(client)

        assert response.status_code == 400
        assert "Reading photos isn't set up on this computer." in html.unescape(response.text)


class ClosedQueue:
    """A photo line that turns everyone away."""

    def __init__(self, reason: type[Exception]) -> None:
        self.reason = reason

    @asynccontextmanager
    async def turn(self, user_id: int, longer_reading: float = 0.0) -> AsyncGenerator[None]:
        raise self.reason
        yield


@pytest.mark.parametrize(
    "reason, status, message",
    [
        (photo_queue.LineFullError, 503, "Several photos are being read right now"),
        (photo_queue.AlreadyInLineError, 429, "Your last photo is still being read."),
    ],
)
def test_someone_turned_away_from_the_line_is_told_why_and_keeps_their_section(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_ocr: list[str | None],
    caplog: pytest.LogCaptureFixture,
    reason: type[Exception],
    status: int,
    message: str,
) -> None:
    recipes = [full_recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 1")
        cast(FastAPI, client.app).state.photo_queue = ClosedQueue(reason)

        response = upload(client, section="Breakfasts")

        assert response.status_code == status
        assert message in response.text
        assert '<option value="Breakfasts" selected' in response.text
        assert response.headers.get("retry-after") == ("30" if status == 503 else None)
        assert fake_ocr == []  # the photo was never opened
        assert not (db_path.parent / "uploads").exists()
        assert "photo" in caplog.text


def test_a_photo_that_takes_too_long_asks_to_try_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def slow(photos: list[bytes], tesseract_cmd: str | None = None) -> None:
        raise webapp.recipe_photo.PhotoTimeoutError

    monkeypatch.setattr(webapp.recipe_photo, "read_photos", slow)
    with running_app(tmp_path, monkeypatch, []) as (client, db_path):
        sign_in(client, db_path, "User 1")

        for _ in range(2):  # the place in the line is given back each time
            response = upload(client)

            assert response.status_code == 503
            assert "Uploading the photo timed out. Please try again." in response.text
        assert not (db_path.parent / "uploads").exists()


def test_after_an_edit_the_owner_is_asked_about_the_photo_and_can_delete_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_ocr: list[str | None]
) -> None:
    with running_app(tmp_path, monkeypatch, []) as (client, db_path):
        sign_in(client, db_path, "User 1")
        recipe_id = upload(client).headers["location"].split("/")[2]
        photo = db_path.parent / "uploads" / f"{recipe_id}.jpg"
        question = "Delete the photo</button>"
        assert question not in client.get(f"/recipes/{recipe_id}").text  # not edited yet

        saved = client.get(save(client, recipe_id).headers["location"]).text
        assert question in saved
        assert photo.is_file()  # saving alone keeps it

        response = client.post(f"/recipes/{recipe_id}/photo/delete", follow_redirects=False)

        assert "Photo deleted." in client.get(response.headers["location"]).text
        assert not photo.exists()
        assert client.get(f"/recipes/{recipe_id}/photo").status_code == 404
        assert "Your photo" not in client.get(f"/recipes/{recipe_id}/edit").text
        assert question not in client.get(save(client, recipe_id).headers["location"]).text


def test_cancel_on_a_new_photo_draft_throws_away_the_recipe_and_its_photo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_ocr: list[str | None]
) -> None:
    with running_app(tmp_path, monkeypatch, []) as (client, db_path):
        sign_in(client, db_path, "User 1")
        recipe_id = upload(client).headers["location"].split("/")[2]
        photo = db_path.parent / "uploads" / f"{recipe_id}.jpg"
        form = client.get(f"/recipes/{recipe_id}/edit?new=photo").text
        assert f'formaction="/recipes/{recipe_id}/discard" formnovalidate>Cancel' in form
        assert "Cancel throws away this draft and your photo" in form

        response = client.post(f"/recipes/{recipe_id}/discard", follow_redirects=False)

        assert response.headers["location"] == "/recipes"
        assert not photo.exists()
        assert client.get(f"/recipes/{recipe_id}").status_code == 404
        assert "Homemade Cocoa" not in client.get("/recipes").text


def test_cancel_keeps_a_recipe_that_was_saved_and_one_you_do_not_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_ocr: list[str | None]
) -> None:
    with running_app(tmp_path, monkeypatch, []) as (client, db_path):
        sign_in(client, db_path, "User 1")
        recipe_id = upload(client).headers["location"].split("/")[2]
        save(client, recipe_id)
        form = client.get(f"/recipes/{recipe_id}/edit").text
        assert "/discard" not in form
        assert f'<a href="/recipes/{recipe_id}">Cancel</a>' in form

        response = client.post(f"/recipes/{recipe_id}/discard", follow_redirects=False)
        assert response.headers["location"] == f"/recipes/{recipe_id}"
        assert (db_path.parent / "uploads" / f"{recipe_id}.jpg").is_file()

        share(db_path, recipe_id, "User 1")
        sign_in(client, db_path, "User 2")
        assert client.post(f"/recipes/{recipe_id}/discard").status_code == 403


def test_cancel_on_a_draft_from_pasted_text_throws_it_away_even_after_a_failed_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with running_app(tmp_path, monkeypatch, []) as (client, db_path):
        sign_in(client, db_path, "User 1")
        recipe_id = from_text(client, PASTED, section="Other").headers["location"].split("/")[2]
        failed = client.post(f"/recipes/{recipe_id}/edit", data={"title": "", "meal_type": "Other"})
        assert failed.status_code == 422
        assert "/discard" in failed.text
        assert "and your photo" not in failed.text

        client.post(f"/recipes/{recipe_id}/discard")

        assert client.get(f"/recipes/{recipe_id}").status_code == 404


def test_only_the_owner_can_delete_the_photo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_ocr: list[str | None]
) -> None:
    with running_app(tmp_path, monkeypatch, []) as (client, db_path):
        sign_in(client, db_path, "User 1")
        recipe_id = upload(client).headers["location"].split("/")[2]
        share(db_path, recipe_id, "User 1")
        sign_in(client, db_path, "User 2")

        assert client.post(f"/recipes/{recipe_id}/photo/delete").status_code == 403
        assert (db_path.parent / "uploads" / f"{recipe_id}.jpg").is_file()


def test_uploading_needs_a_sign_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with running_app(tmp_path, monkeypatch, []) as (client, _):
        assert upload(client).headers["location"] == "/login"


def test_a_saved_edit_of_a_draft_keeps_its_photo_beside_the_form(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_ocr: list[str | None]
) -> None:
    with running_app(tmp_path, monkeypatch, []) as (client, db_path):
        sign_in(client, db_path, "User 1")
        recipe_id = upload(client).headers["location"].split("/")[2]

        refused = save(client, recipe_id, title="", ingredients="")
        reopened = client.get(f"/recipes/{recipe_id}/edit")

        assert f'src="/recipes/{recipe_id}/photo"' in refused.text
        assert f'src="/recipes/{recipe_id}/photo"' in reopened.text


def test_a_recipe_without_servings_saves_and_opens_without_a_servings_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [full_recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 1")

        response = save(
            client,
            "soup-1",
            title="Mushrooms in Tamari",
            servings="",
            ingredients="mushrooms\nliquid aminos or tamari",
            instructions="Soak the mushrooms.",
        )

        assert response.status_code == 303
        page = client.get(response.headers["location"]).text
        assert "<strong>Saved.</strong>" in page
        assert "A few things to check" not in page
        assert "Mushrooms in Tamari" in page
        assert "liquid aminos or tamari" in page
        assert "Servings:" not in page


def test_the_source_can_be_set_changed_shown_and_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [full_recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 1")
        assert "Source:" not in client.get("/recipes/soup-1").text
        assert 'name="credit"' in client.get("/recipes/soup-1/edit").text

        save(client, "soup-1", credit="Simply Mushrooms by Jane Doe")
        assert "Source: Simply Mushrooms by Jane Doe" in client.get("/recipes/soup-1").text
        assert 'value="Simply Mushrooms by Jane Doe"' in client.get("/recipes/soup-1/edit").text

        save(client, "soup-1", credit="The Mushroom Book by Sam Roe")
        assert "Source: The Mushroom Book by Sam Roe" in client.get("/recipes/soup-1").text

        share(db_path, "soup-1", "User 1")
        sign_in(client, db_path, "User 2")
        assert "Source: The Mushroom Book by Sam Roe" in client.get("/recipes/soup-1").text

        sign_in(client, db_path, "User 1")
        save(client, "soup-1", credit="")
        assert "Source:" not in client.get("/recipes/soup-1").text


def test_a_source_with_markup_is_shown_as_plain_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [full_recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 1")

        save(client, "soup-1", credit="<script>alert(1)</script> Jane")

        page = client.get("/recipes/soup-1").text
        assert "<script>alert(1)</script>" not in page
        assert "&lt;script&gt;" in page


def test_a_source_that_is_too_long_is_refused_with_the_form_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [full_recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 1")

        response = save(client, "soup-1", credit="x" * 400, notes="keep this")

        assert response.status_code == 422
        assert "The source is too long" in response.text
        assert "keep this" in response.text


def test_the_category_is_picked_from_the_standard_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    soup = full_recipe_json("soup-1", "Lentil Soup", "User 1")
    soup["meal_type"] = "Desserts"
    with running_app(tmp_path, monkeypatch, [soup]) as (client, db_path):
        sign_in(client, db_path, "User 1")
        form = client.get("/recipes/soup-1/edit").text
        assert '<option value="Desserts" selected>' in form
        assert '<option value="Main Dishes">' in form
        assert '<option value="Vegetable Sides">' in form

        save(client, "soup-1", meal_type="Main Dishes")
        listing = client.get("/recipes").text
        assert "Main Dishes" in listing
        assert "Desserts" not in listing

        save(client, "soup-1", meal_type="Made Up")  # not on the list: the category stays
        assert '<option value="Main Dishes" selected>' in client.get("/recipes/soup-1/edit").text


def test_an_old_category_stays_selectable_until_the_recipe_is_moved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    soup = full_recipe_json("soup-1", "Lentil Soup", "User 1")
    soup["meal_type"] = "Raw"
    with running_app(tmp_path, monkeypatch, [soup]) as (client, db_path):
        sign_in(client, db_path, "User 1")
        assert '<option value="Raw" selected>' in client.get("/recipes/soup-1/edit").text


def two_gazpachos(user: str = "User 1") -> list[dict]:
    return [
        full_recipe_json("gaz-1", "Gazpacho", user),
        full_recipe_json("gaz-2", "Gazpacho Soup", user),
        full_recipe_json("pie-1", "Apple Pie", user),
    ]


def test_deleting_asks_first_and_then_removes_the_recipe_for_good(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with running_app(tmp_path, monkeypatch, two_gazpachos()) as (client, db_path):
        sign_in(client, db_path, "User 1")
        assert 'href="/recipes/gaz-1/delete"' in client.get("/recipes/gaz-1").text
        photo = tmp_path / "uploads" / "gaz-1.jpg"
        photo.parent.mkdir()
        photo.write_bytes(b"x")
        conn = webapp_db.init_db(db_path)
        conn.execute("UPDATE recipes SET photo_file = 'gaz-1.jpg' WHERE id = 'gaz-1'")
        conn.commit()
        conn.close()

        ask = client.get("/recipes/gaz-1/delete")
        assert "can't be undone" in ask.text
        assert client.get("/recipes/gaz-1").status_code == 200  # asking deletes nothing

        done = client.post("/recipes/gaz-1/delete", follow_redirects=False)

        assert done.headers["location"] == "/recipes"
        assert client.get("/recipes/gaz-1").status_code == 404
        assert "Gazpacho<" not in client.get("/recipes").text
        assert not photo.exists()


def test_only_the_owner_can_delete_or_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with running_app(tmp_path, monkeypatch, two_gazpachos()) as (client, db_path):
        sign_in(client, db_path, "User 2")
        assert client.get("/recipes/gaz-1/delete").status_code == 404
        assert client.post("/recipes/gaz-1/delete").status_code == 404

        for recipe_id in ("gaz-1", "gaz-2", "pie-1"):
            share(db_path, recipe_id, "User 1")
        sign_in(client, db_path, "User 2")
        assert 'href="/recipes/gaz-1/delete"' not in client.get("/recipes/gaz-1").text
        assert client.get("/recipes/gaz-1/delete").status_code == 403
        assert client.post("/recipes/gaz-1/delete").status_code == 403
        assert client.get("/recipes/gaz-1/merge").status_code == 403
        assert client.post("/recipes/gaz-1/merge", data={"other": "gaz-2"}).status_code == 403
        assert client.get("/recipes/gaz-1").status_code == 200


def test_deleting_and_merging_need_a_sign_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with running_app(tmp_path, monkeypatch, two_gazpachos()) as (client, _):
        for path in ("/recipes/gaz-1/delete", "/recipes/gaz-1/merge"):
            assert client.get(path, follow_redirects=False).status_code == 303
            assert client.post(path, follow_redirects=False).headers["location"] == "/login"


def dosas() -> list[dict]:
    """Two copies of one dish: one with salt and oil to taste, one with amounts."""
    from astras_recipe_app.ingredient_parsing import parse_ingredient_line

    crepes = full_recipe_json("dosa-1", "Dosa Crepes", "User 1")
    wraps = full_recipe_json("dosa-2", "Dosa Wraps", "User 1")
    crepes["ingredients"] += [parse_ingredient_line(x) for x in ("salt to taste", "oil")]
    wraps["ingredients"] += [parse_ingredient_line(x) for x in ("1 tsp salt", "2 Tbsp oil")]
    wraps["notes"] = "Chill it."
    return [crepes, wraps, full_recipe_json("pie-1", "Apple Pie", "User 1")]


def test_merging_lists_likely_copies_first_then_shows_the_two_side_by_side(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with running_app(tmp_path, monkeypatch, dosas()) as (client, db_path):
        sign_in(client, db_path, "User 1")
        assert 'href="/recipes/dosa-1/merge"' in client.get("/recipes/dosa-1").text

        choose = client.get("/recipes/dosa-1/merge").text
        assert choose.index("Dosa Wraps") < choose.index("Apple Pie")
        assert "?other=dosa-2" in choose

        page = client.get("/recipes/dosa-1/merge?other=dosa-2").text
        assert "salt to taste" in page
        assert "1 tsp salt" in page
        assert "2 Tbsp oil" in page
        assert 'name="other" value="dosa-2"' in page
        assert "can't be undone" in page
        # the line with an amount is chosen to start with
        assert 'name="ing_2" value="right" checked' in page
        assert 'name="ing_2" value="left" checked' not in page
        assert client.get("/recipes/dosa-2").status_code == 200  # looking merges nothing


def test_merging_keeps_the_lines_the_person_picked_and_deletes_the_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with running_app(tmp_path, monkeypatch, dosas()) as (client, db_path):
        sign_in(client, db_path, "User 1")

        done = client.post(
            "/recipes/dosa-1/merge",
            data={"other": "dosa-2", "ing_2": "left", "pick_title": "right"},
            follow_redirects=False,
        )

        assert done.headers["location"] == "/recipes/dosa-1?merged=1"
        page = " ".join(client.get(done.headers["location"]).text.split())
        assert "Merged." in page
        assert "Dosa Wraps" in page  # the title was taken from the other
        assert "tsp salt" in page  # the line with an amount was the default
        assert "Tbsp oil" not in page  # the person kept `oil`
        assert "Chill it." in page  # notes: only the other has them
        assert client.get("/recipes/dosa-2").status_code == 404
        assert "Dosa Crepes" not in client.get("/recipes").text


def test_a_merge_with_no_ingredient_shows_the_page_again_and_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with running_app(tmp_path, monkeypatch, dosas()) as (client, db_path):
        sign_in(client, db_path, "User 1")
        leave_out = {f"ing_{i}": "none" for i in range(3)}

        response = client.post("/recipes/dosa-1/merge", data={"other": "dosa-2", **leave_out})

        assert response.status_code == 422
        assert "be merged yet" in response.text
        assert "Add at least one ingredient" in response.text
        assert client.get("/recipes/dosa-2").status_code == 200


def test_a_bad_merge_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with running_app(tmp_path, monkeypatch, two_gazpachos()) as (client, db_path):
        sign_in(client, db_path, "User 1")
        assert client.post("/recipes/gaz-1/merge", data={"other": "gaz-1"}).status_code == 400
        assert client.post("/recipes/gaz-1/merge", data={"other": "nope"}).status_code == 404
        assert client.post("/recipes/gaz-1/merge", data={}).status_code == 404
        assert client.get("/recipes/gaz-1/merge?other=gaz-1").status_code == 200
        assert client.get("/recipes/gaz-2").status_code == 200


def test_the_copyright_wording_is_written_once_and_every_page_includes_it() -> None:
    """One place holds the copyright note, so no page can show a different one."""
    partial = "disclaimer_partial.html"
    assert "protected by copyright" in (webapp.TEMPLATE_DIR / partial).read_text(encoding="utf-8")
    pages = sorted(
        page for page in webapp.TEMPLATE_DIR.glob("*.html") if not page.stem.endswith("_partial")
    )
    assert len(pages) > 1

    for page in pages:
        text = page.read_text(encoding="utf-8")
        assert f'{{% include "{partial}" %}}' in text, f"{page.name} has no copyright note"
        for wording in ("protected by copyright", "outside the family"):
            assert wording not in text.lower(), f"{page.name} has its own copyright wording"


# -------------------------
# Typing in a new recipe
# -------------------------


def type_in(client: TestClient, **fields: str):
    typed = {
        "title": "Chana Masala",
        "meal_type": "Main Dishes",
        "ingredients": "2 cups chickpeas\n1 onion",
        "instructions": "Simmer.",
        **fields,
    }
    return client.post("/recipes/new", data=typed, follow_redirects=False)


def test_the_list_offers_an_empty_form_for_a_new_recipe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with running_app(tmp_path, monkeypatch, []) as (client, db_path):
        sign_in(client, db_path, "User 2")
        assert 'href="/recipes/new"' in client.get("/recipes").text

        page = client.get("/recipes/new")

        assert page.status_code == 200
        assert "<h1>Add a recipe</h1>" in page.text
        assert 'action="/recipes/new"' in page.text
        assert 'id="title" name="title" value=""' in page.text
        assert "Choose one" in page.text
        assert "None" not in page.text


def test_a_typed_in_recipe_is_saved_private_and_owned_by_its_author(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with running_app(tmp_path, monkeypatch, []) as (client, db_path):
        sign_in(client, db_path, "User 2")

        response = type_in(client)

        assert response.status_code == 303
        page = client.get(response.headers["location"]).text
        assert "Saved." in page
        assert "chickpeas" in page
        listing = client.get("/recipes").text
        assert "Chana Masala" in listing
        assert "Main Dishes" in listing
        assert "Private" in listing
        recipe_path = response.headers["location"].partition("?")[0]
        assert client.get(f"{recipe_path}/edit").status_code == 200

        sign_in(client, db_path, "User 1")
        assert client.get(recipe_path).status_code == 404
        share(db_path, recipe_path.rpartition("/")[2], "User 2")
        assert "Chana Masala" in client.get(recipe_path).text


@pytest.mark.parametrize(
    ("missing", "message"),
    [
        ({"title": " "}, "Every recipe needs a title."),
        ({"meal_type": ""}, "Choose a category."),
        ({"meal_type": "Made Up"}, "Choose a category."),
        ({"ingredients": ""}, "Add at least one ingredient"),
        ({"servings": "a few"}, "Servings should be a number"),
    ],
)
def test_an_incomplete_new_recipe_is_not_saved_and_keeps_what_was_typed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing: dict[str, str], message: str
) -> None:
    with running_app(tmp_path, monkeypatch, []) as (client, db_path):
        sign_in(client, db_path, "User 2")

        response = type_in(client, notes="Use dried chickpeas", **missing)

        assert response.status_code == 422
        assert message in response.text
        assert "Use dried chickpeas" in response.text
        assert 'action="/recipes/new"' in response.text
        assert "Chana Masala" not in client.get("/recipes").text


def test_saving_the_same_new_recipe_twice_makes_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with running_app(tmp_path, monkeypatch, []) as (client, db_path):
        sign_in(client, db_path, "User 2")
        first = type_in(client).headers["location"]

        assert type_in(client).headers["location"] == first
        assert type_in(client, ingredients="3 cups chickpeas").headers["location"] != first
        with_notes = type_in(client, notes="Better the next day").headers["location"]
        assert with_notes != first  # never drop something new that was typed
        assert "Better the next day" in client.get(with_notes).text

        sign_in(client, db_path, "User 1")  # someone else's identical recipe is their own
        assert type_in(client).headers["location"] != first


def test_typing_in_a_recipe_needs_a_sign_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with running_app(tmp_path, monkeypatch, []) as (client, _):
        assert type_in(client).headers["location"] == "/login"
        assert client.get("/recipes/new", follow_redirects=False).status_code == 303


# -------------------------
# Adding a recipe from text
# -------------------------

PASTED = """Hi! Here is the recipe.

Hot Cocoa

Ingredients
2 cups milk
2 Tbsp cocoa

Directions
Heat the milk.
Whisk in the cocoa."""


def from_text(client: TestClient, text: str = "", file: tuple | None = None, **form: str):
    files = {"file": file or ("", b"", "application/octet-stream")}
    return client.post(
        "/recipes/from-text", data={"text": text, **form}, files=files, follow_redirects=False
    )


def test_pasted_text_becomes_a_private_draft_with_a_note_to_check_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with running_app(tmp_path, monkeypatch, []) as (client, db_path):
        sign_in(client, db_path, "User 1")
        assert 'href="/recipes/from-text"' in client.get("/recipes").text
        page = client.get("/recipes/from-text").text
        assert "<textarea" in page
        assert "protected by copyright" in page

        response = from_text(client, PASTED, section="Breakfasts")

        location = response.headers["location"]
        assert location.startswith("/recipes/hot-cocoa-")
        assert location.endswith("/edit?new=text")
        form = client.get(location).text
        assert "We sorted your text into a recipe." in form
        assert "2 cups milk" in form
        assert "Hi! Here is the recipe." in form  # nothing is thrown away
        assert '<option value="Breakfasts" selected' in form
        assert "Private</span>" in client.get("/recipes").text
        again = from_text(client, PASTED, section="Breakfasts")  # a double click
        assert again.headers["location"] == location


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "cp1252"])
def test_a_text_file_is_read_whatever_its_encoding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, encoding: str
) -> None:
    with running_app(tmp_path, monkeypatch, []) as (client, db_path):
        sign_in(client, db_path, "User 1")
        data = PASTED.replace("Hot Cocoa", "Café Cocoa").encode(encoding)

        response = from_text(client, file=("cocoa.txt", data, "text/plain"))

        assert "Café Cocoa" in client.get(response.headers["location"]).text


@pytest.mark.parametrize(
    "text, file, message",
    [
        ("", None, "Paste a recipe first."),
        ("   \n", None, "Paste a recipe first."),
        ("", ("r.pdf", b"%PDF-1.7 recipe", "application/pdf"), "isn't a plain text file"),
        ("", ("r.docx", b"PK\x03\x04 word", "application/octet-stream"), "isn't a plain text"),
        ("", ("r.txt", b"x" * (200 * 1024 + 1), "text/plain"), "too large"),
        ("", ("r.txt", b"12 34\n", "text/plain"), "There's no text in that file."),
        ("Soup", ("r.txt", b"Soup", "text/plain"), "not both"),
        ("a" * 50_001, None, "Add one recipe at a time."),
    ],
)
def test_text_that_cannot_be_used_says_why_and_keeps_what_was_pasted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str, file: tuple | None, message: str
) -> None:
    with running_app(tmp_path, monkeypatch, []) as (client, db_path):
        sign_in(client, db_path, "User 1")

        response = from_text(client, text, file, section="Breakfasts")

        assert response.status_code == 400
        assert message in html.unescape(response.text)
        assert '<option value="Breakfasts" selected' in response.text
        if text.strip() and len(text) < 100:
            assert f">\n{text}</textarea>" in response.text
        assert "/recipes/" not in client.get("/recipes").text.split("Add from text")[1]


def test_adding_from_text_needs_a_sign_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with running_app(tmp_path, monkeypatch, []) as (client, _):
        assert client.get("/recipes/from-text", follow_redirects=False).status_code == 303
        assert from_text(client, PASTED).headers["location"] == "/login"
