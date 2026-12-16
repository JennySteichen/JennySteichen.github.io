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
        assert "only you can see this recipe" in page
        assert "Share with the family" in page
        assert "Private</span>" in client.get("/recipes").text

        shared = client.post(
            "/recipes/soup-1/visibility", content="visibility=family", follow_redirects=False
        )
        assert shared.status_code == 303
        assert shared.headers["location"] == "/recipes/soup-1"
        page = client.get("/recipes/soup-1").text
        assert "everyone in the family can see this recipe" in page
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
        assert "Someone else made it and recommended it" in page
        assert 'name="stars"' not in page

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
        assert "Someone else made it and recommended it" not in page  # the contributor's choice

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
        family = page.split("What the family says")[1]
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


def test_the_contributor_cannot_give_stars_to_their_own_recipe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 1")

        assert mark(client, "soup-1", "stars=5").status_code == 400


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
            page.index("Your rating"),
            page.index("<h2>Ingredients"),
            page.index("<h2>Directions"),
            page.index("What the family says"),
            page.index("<h2>Nutrition"),
        ]
        assert order == sorted(order)
        assert "Source files" not in page
        assert "How well do you know this recipe?" in page
        assert "Only you see" not in page  # no explanation under the rating rows
        assert page.count('class="mark-row"') == 2  # experience and stars, one line each


def test_the_contributors_rating_has_one_row_and_no_stars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 1")

        page = client.get("/recipes/soup-1").text

        assert page.count('class="mark-row"') == 1
        assert "Shown to the family" in page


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

        assert "window.print()" in page
        assert "download" not in page.lower()  # one button: the print dialog saves a PDF
        assert "@media print" in page
        for part in ("top-links", "sharing", "marks"):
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
            assert "private use" in page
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
        assert response.headers["location"] == "/recipes/soup-1"
        page = client.get("/recipes/soup-1").text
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


def test_something_that_looks_off_is_saved_and_the_form_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipes = [full_recipe_json("soup-1", "Lentil Soup", "User 1")]
    with running_app(tmp_path, monkeypatch, recipes) as (client, db_path):
        sign_in(client, db_path, "User 1")

        response = save(client, "soup-1", title="Soups:", instructions="", servings="")

        assert response.status_code == 200
        assert "Saved. A few things to check:" in response.text
        assert "ends with a colon" in response.text
        assert "no steps yet" in response.text
        assert "Servings are missing" in response.text
        assert "Soups:" in client.get("/recipes").text

        reopened = client.get("/recipes/soup-1/edit").text
        assert "A few things to check:" in reopened
        assert "Saved." not in reopened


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
