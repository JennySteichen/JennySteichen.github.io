"""Tests for the recipe app with the real sign-in (`auth.mode: cognito`). Cognito is replaced
by fake_cognito, so nothing goes over the network. webapp_routes_test.py covers the recipe
pages themselves, with the stand-in sign-in."""

from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from astras_recipe_app import auth, cognito_auth, sessions, webapp, webapp_db
from astras_recipe_app.config_utils import ConfigError
from fake_cognito import BASE, ENV, SAME_SITE, FakeCognito

BROWSER = {"accept": "text/html"}
RECIPE = {
    "id": "soup-1",
    "title": "Lentil Soup",
    "meal_type": "Soup",
    "content_hash": "soup-1-hash",
    "source": {"file_path": "fixture.txt", "file_type": "txt"},
    "ingredients": [
        {"raw_text": "lentils", "quantity": None, "unit": None, "name": "lentils", "notes": None}
    ],
    "instructions": ["Boil the lentils."],
}


@pytest.fixture
def cognito():
    return FakeCognito()


@pytest.fixture
def db_path(tmp_path):
    """A database where User 1, who has never signed in, owns one private recipe."""
    path = tmp_path / "webapp.db"
    conn = webapp_db.init_db(path)
    owner = webapp_db.get_or_create_user(conn, "User 1")
    webapp_db.create_recipe(conn, RECIPE, owner, None)
    conn.close()
    return path


@pytest.fixture(autouse=True)
def no_logging_setup(monkeypatch):
    monkeypatch.setattr(webapp, "configure_logging_from_config", lambda _config: None)


def make_app(db_path, cognito, env=ENV, mode="cognito", **config):
    return webapp.create_app(
        {"auth": {"mode": mode}, **config},
        db_path,
        env,
        post_form=cognito.post_form,
        signing_key=cognito.signing_key,
        clock=lambda: 1_000_040.0,
    )


@pytest.fixture
def client(db_path, cognito):
    app = make_app(db_path, cognito)
    with TestClient(app, base_url=BASE, follow_redirects=False) as test_client:
        yield test_client


def sign_in(client, cognito):
    """A whole sign-in through the fake Cognito; returns the callback's response."""
    query = parse_qs(urlsplit(client.get("/login").headers["location"]).query)
    cognito.nonce = query["nonce"][0]
    return client.get("/auth/callback", params={"state": query["state"][0], "code": "code-1"})


def users(db_path):
    conn = webapp_db.init_db(db_path)
    try:
        return {user["name"]: user for user in webapp_db.list_users(conn)}
    finally:
        conn.close()


def newest_user_id(db_path):
    return max(user["id"] for user in users(db_path).values())


def approve_newest(db_path):
    conn = webapp_db.init_db(db_path)
    webapp_db.set_approved(conn, newest_user_id(db_path), True)
    conn.close()


def link_newest_to_user_1(db_path):
    conn = webapp_db.init_db(db_path)
    webapp_db.link_identity(conn, newest_user_id(db_path), users(db_path)["User 1"]["id"])
    conn.close()


def signed_in_as_someone_new(client, cognito, db_path):
    sign_in(client, cognito)
    approve_newest(db_path)
    response = sign_in(client, cognito)
    assert response.headers["location"] == "/recipes"


def signed_in_as_user_1(client, cognito, db_path):
    sign_in(client, cognito)
    link_newest_to_user_1(db_path)
    response = sign_in(client, cognito)
    assert response.headers["location"] == "/recipes"


# -------------------------
# Without a sign-in
# -------------------------


def test_a_visitor_gets_a_welcome_page_with_sign_in_and_the_privacy_policy(client):
    response = client.get("/")

    assert response.status_code == 200
    assert 'href="/login"' in response.text
    assert 'href="/privacy"' in response.text
    assert client.get("/privacy").status_code == 200
    assert client.get("/health").json() == {"status": "ok"}


def test_every_other_page_needs_a_sign_in(client):
    public = {"/", "/health", "/privacy", "/login", cognito_auth.CALLBACK_PATH}
    checked = 0
    for route in webapp.router.routes:
        path = getattr(route, "path", "").replace("{recipe_id}", "soup-1")
        if path in public:
            continue
        for method in getattr(route, "methods", None) or ():
            # A fresh made-up cookie skips the early limit, so each page's own check answers.
            client.cookies.set(sessions.COOKIE_NAME, "made-up")
            response = client.request(method, path, headers=SAME_SITE)
            assert response.status_code == 401, (method, path)
            assert "Lentil" not in response.text
            checked += 1
    assert checked >= 12


def test_a_browser_gets_a_page_with_a_sign_in_link_and_a_script_gets_json(client):
    page = client.get("/recipes", headers=BROWSER)
    assert page.status_code == 401
    assert 'href="/login"' in page.text

    assert client.get("/recipes").json() == {"detail": "Not signed in"}


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_the_api_docs_are_switched_off(client, path):
    assert client.get(path).status_code == 404


def test_the_stand_in_sign_in_does_not_exist_with_cognito(client, db_path):
    user_id = users(db_path)["User 1"]["id"]

    posted = client.post("/login", headers=SAME_SITE, content=f"user_id={user_id}")
    assert posted.status_code == 405
    client.cookies.set(auth.COOKIE_NAME, auth.make_session(user_id, b"any secret"))
    assert client.get("/recipes").status_code == 401


# -------------------------
# Signing in and out
# -------------------------


def test_a_first_sign_in_waits_for_approval_and_sees_no_recipes(client, cognito, db_path):
    response = sign_in(client, cognito)

    assert response.status_code == 403
    assert "Waiting for approval" in response.text
    assert sessions.COOKIE_NAME not in client.cookies
    assert client.get("/recipes").status_code == 401


def test_a_failed_sign_in_offers_to_try_again(client):
    response = client.get("/auth/callback", params={"error": "access_denied"})

    assert response.status_code == 400
    assert "Signing in failed" in response.text
    assert 'href="/login"' in response.text


def test_someone_new_with_the_same_name_does_not_get_the_owners_recipes(client, cognito, db_path):
    signed_in_as_someone_new(client, cognito, db_path)

    listing = client.get("/recipes")
    assert listing.status_code == 200
    assert "Lentil Soup" not in listing.text
    assert client.get("/recipes/soup-1").status_code == 404


def test_linking_a_sign_in_to_an_existing_user_gives_them_their_recipes(client, cognito, db_path):
    signed_in_as_user_1(client, cognito, db_path)

    assert list(users(db_path)) == ["User 1"]
    assert "Lentil Soup" in client.get("/recipes").text
    assert client.get("/recipes/soup-1/edit").status_code == 200
    home = client.get("/")
    assert (home.status_code, home.headers["location"]) == (307, "/recipes")


def test_revoking_someone_signs_them_out_on_their_next_request(client, cognito, db_path):
    signed_in_as_user_1(client, cognito, db_path)
    conn = webapp_db.init_db(db_path)
    webapp_db.set_approved(conn, users(db_path)["User 1"]["id"], False)
    conn.close()

    assert client.get("/recipes/soup-1").status_code == 401


def test_signing_out_ends_the_session_here_and_at_cognito(client, cognito, db_path):
    signed_in_as_user_1(client, cognito, db_path)
    old_cookie = client.cookies[sessions.COOKIE_NAME]

    response = client.post("/logout", headers=SAME_SITE)

    assert response.headers["location"].startswith(f"{ENV['COGNITO_DOMAIN']}/logout?")
    client.cookies.set(sessions.COOKIE_NAME, old_cookie)
    assert client.get("/recipes").status_code == 401


# -------------------------
# Forged posts and request limits
# -------------------------


@pytest.mark.parametrize("headers", [{}, {"origin": "https://evil.example.net"}])
def test_a_change_posted_from_another_site_is_refused(client, cognito, db_path, headers):
    signed_in_as_user_1(client, cognito, db_path)

    assert client.post("/recipes/soup-1/delete", headers=headers).status_code == 403
    assert client.get("/recipes/soup-1").status_code == 200

    assert client.post("/recipes/soup-1/delete", headers=SAME_SITE).status_code == 303
    assert client.get("/recipes/soup-1").status_code == 404


def test_the_request_limits_apply_to_the_recipe_app(db_path, cognito):
    limits = {"login": {"per_client": 1}, "invalid_session": {"per_client": 2}}
    app = make_app(db_path, cognito, rate_limits=limits)
    with TestClient(app, base_url=BASE, follow_redirects=False) as client:
        assert [client.get("/login").status_code for _ in range(2)] == [303, 429]
        assert [client.get("/recipes").status_code for _ in range(3)] == [401, 401, 429]


# -------------------------
# Turning photo upload off
# -------------------------


def test_photo_upload_can_be_turned_off(db_path, cognito):
    app = make_app(db_path, cognito, photo_upload=False)
    with TestClient(app, base_url=BASE, follow_redirects=False) as client:
        signed_in_as_user_1(client, cognito, db_path)

        assert 'href="/upload"' not in client.get("/recipes").text
        assert client.get("/upload").status_code == 404
        photo = {"photo": ("a.jpg", b"not read", "image/jpeg")}
        assert client.post("/upload", headers=SAME_SITE, files=photo).status_code == 404


def test_the_upload_page_says_how_long_photos_are_kept_from_the_setting(db_path, cognito):
    app = make_app(db_path, cognito, photo_days=12)
    with TestClient(app, base_url=BASE, follow_redirects=False) as client:
        signed_in_as_user_1(client, cognito, db_path)

        assert "We keep your photo for at most 12 days." in client.get("/upload").text


def test_photo_upload_is_on_by_default(client, cognito, db_path):
    signed_in_as_user_1(client, cognito, db_path)

    assert 'href="/upload"' in client.get("/recipes").text


# -------------------------
# Failing closed
# -------------------------


def test_the_app_does_not_start_with_the_stand_in_on_a_server(db_path, cognito):
    app = make_app(db_path, cognito, mode="dev")

    with pytest.raises(ConfigError, match="has no passwords"), TestClient(app):
        pass


def test_the_app_does_not_start_without_a_sign_in_mode(db_path, cognito):
    app = make_app(db_path, cognito, mode=None)

    with pytest.raises(ConfigError, match="auth.mode must be"), TestClient(app):
        pass


def test_the_app_does_not_start_without_its_cognito_settings(db_path, cognito):
    app = make_app(db_path, cognito, env={**ENV, "SESSION_SECRET": ""})

    with pytest.raises(cognito_auth.SettingsError, match="SESSION_SECRET"), TestClient(app):
        pass
