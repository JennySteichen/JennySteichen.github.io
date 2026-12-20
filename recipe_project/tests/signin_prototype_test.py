"""Tests for the sign-in prototype's pages (signin_prototype.py). Cognito is replaced by a
test signing key and a fake token endpoint, so nothing goes over the network."""

import time
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from astras_recipe_app import cognito_auth, sessions, signin_prototype, webapp_db
from astras_recipe_app.config_utils import ConfigError

BASE = "https://recipes.example.com"
ENV = {
    "AWS_REGION": "us-east-1",
    "COGNITO_USER_POOL_ID": "us-east-1_Example",
    "COGNITO_CLIENT_ID": "client-123",
    "COGNITO_CLIENT_SECRET": "client-secret-value",
    "COGNITO_DOMAIN": "https://example.auth.us-east-1.amazoncognito.com",
    "APP_BASE_URL": BASE,
    "SESSION_SECRET": "s" * 40,
}
ISSUER = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_Example"
POOL_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
SAME_SITE = {"origin": BASE}


class FakeCognito:
    """The token endpoint: hands back an ID token for whoever `signs_in_as` names."""

    def __init__(self):
        self.subject = "sub-1"
        self.email = "user1@example.com"
        self.name = "User 1"
        self.nonce = ""

    def post_form(self, _url, _data, _headers):
        now = int(time.time())
        claims = {
            "iss": ISSUER,
            "aud": "client-123",
            "sub": self.subject,
            "token_use": "id",
            "nonce": self.nonce,
            "email": self.email,
            "name": self.name,
            "iat": now,
            "exp": now + 3600,
        }
        return {"id_token": jwt.encode(claims, POOL_KEY, algorithm="RS256")}

    def signing_key(self, _token):
        return POOL_KEY.public_key()


@pytest.fixture
def cognito():
    return FakeCognito()


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "signin.db"


@pytest.fixture
def client(db_path, cognito):
    app = signin_prototype.create_app(
        {"paths": {"signin_db": str(db_path)}},
        ENV,
        post_form=cognito.post_form,
        signing_key=cognito.signing_key,
    )
    with TestClient(app, base_url=BASE, follow_redirects=False) as test_client:
        yield test_client


def start(client, cognito):
    """GET /login, as the browser does; returns the state Cognito will send back."""
    response = client.get("/login")
    assert response.status_code == 303
    query = parse_qs(urlsplit(response.headers["location"]).query)
    cognito.nonce = query["nonce"][0]
    return query["state"][0]


def sign_in(client, cognito):
    """A whole sign-in through the fake Cognito; returns the callback's response."""
    state = start(client, cognito)
    return client.get("/auth/callback", params={"state": state, "code": "code-1"})


def user_named(db_path, name):
    conn = webapp_db.init_db(db_path)
    try:
        return next(u for u in webapp_db.list_users(conn) if u["name"] == name)
    finally:
        conn.close()


def approve(db_path, name):
    conn = webapp_db.init_db(db_path)
    try:
        webapp_db.set_approved(conn, user_named(db_path, name)["id"], True)
    finally:
        conn.close()


def signed_in_approved(client, cognito, db_path):
    sign_in(client, cognito)  # the first sign-in creates the user, unapproved
    approve(db_path, "User 1")
    response = sign_in(client, cognito)
    assert response.status_code == 303
    return response


# -------------------------
# Public pages and what is switched off
# -------------------------


def test_anyone_can_read_the_privacy_policy_from_the_home_page(client):
    response = client.get("/privacy")

    assert response.status_code == 200
    assert "Privacy Policy" in response.text
    assert "protected by copyright" in response.text
    assert "set-cookie" not in response.headers
    assert 'href="/privacy"' in client.get("/").text


def test_health_says_only_that_the_app_is_running(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert "set-cookie" not in response.headers


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_the_api_docs_are_switched_off(client, path):
    assert client.get(path).status_code == 404


def test_the_stand_in_sign_in_does_not_exist_here(client):
    assert client.post("/login", headers=SAME_SITE, data={"user_id": "1"}).status_code == 405


def test_the_home_page_offers_sign_in_to_a_visitor(client):
    response = client.get("/")

    assert response.status_code == 200
    assert 'href="/login"' in response.text


# -------------------------
# Signing in
# -------------------------


def test_sign_in_starts_at_cognito_with_a_login_cookie(client):
    response = client.get("/login")

    assert response.status_code == 303
    assert response.headers["location"].startswith(
        "https://example.auth.us-east-1.amazoncognito.com/oauth2/authorize?"
    )
    cookie = response.headers["set-cookie"]
    assert cookie.startswith("family_recipes_login=")
    assert "HttpOnly" in cookie
    assert "Secure" in cookie
    assert "samesite=lax" in cookie.lower()


def test_a_first_sign_in_waits_for_approval_without_a_session(client, cognito, db_path):
    response = sign_in(client, cognito)

    assert response.status_code == 403
    assert "approve" in response.text
    assert sessions.COOKIE_NAME not in client.cookies
    user = user_named(db_path, "User 1")
    assert (user["is_approved"], user["is_admin"]) == (0, 0)
    assert client.get("/me").status_code == 401


def test_an_approved_user_is_signed_in_and_greeted_by_their_stored_name(client, cognito, db_path):
    response = signed_in_approved(client, cognito, db_path)

    assert response.headers["location"] == "/protected"
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "Secure" in cookie
    greeting = client.get("/protected")
    assert greeting.status_code == 200
    assert "Hello, User 1!" in greeting.text
    me = client.get("/me").json()
    assert me == {
        "id": user_named(db_path, "User 1")["id"],
        "name": "User 1",
        "email": "user1@example.com",
        "is_admin": False,
    }


def test_two_testers_each_see_only_themselves(client, cognito, db_path):
    signed_in_approved(client, cognito, db_path)
    first_cookie = client.cookies[sessions.COOKIE_NAME]
    client.cookies.clear()
    cognito.subject, cognito.email, cognito.name = "sub-2", "user2@example.com", "User 2"
    sign_in(client, cognito)
    approve(db_path, "User 2")
    sign_in(client, cognito)

    assert client.get("/me").json()["name"] == "User 2"
    client.cookies.clear()
    client.cookies.set(sessions.COOKIE_NAME, first_cookie)
    assert client.get("/me").json()["name"] == "User 1"


def test_signing_in_again_while_signed_in_goes_straight_to_the_greeting(client, cognito, db_path):
    signed_in_approved(client, cognito, db_path)

    response = client.get("/login")

    assert response.status_code == 303
    assert response.headers["location"] == "/protected"


@pytest.mark.parametrize(
    "params",
    [
        {"state": "wrong-state", "code": "code-1"},
        {"code": "code-1"},
        {"error": "access_denied"},
    ],
)
def test_a_callback_that_does_not_match_this_browsers_sign_in_is_refused(
    client, cognito, db_path, params
):
    start(client, cognito)

    response = client.get("/auth/callback", params=params)

    assert response.status_code == 400
    assert "Signing in" in response.text
    assert sessions.COOKIE_NAME not in client.cookies
    conn = webapp_db.init_db(db_path)
    assert webapp_db.list_users(conn) == []
    conn.close()


def test_a_callback_without_a_login_cookie_is_refused(client, cognito):
    state = start(client, cognito)
    client.cookies.clear()

    response = client.get("/auth/callback", params={"state": state, "code": "code-1"})

    assert response.status_code == 400


# -------------------------
# Who may see what
# -------------------------


def test_a_visitor_cannot_see_the_protected_pages(client):
    assert client.get("/me").status_code == 401
    response = client.get("/protected")
    assert response.status_code == 401
    assert 'href="/login"' in response.text


def test_a_made_up_session_cookie_signs_nobody_in(client, cognito, db_path):
    signed_in_approved(client, cognito, db_path)
    client.cookies.clear()
    client.cookies.set(sessions.COOKIE_NAME, "made-up-value")

    assert client.get("/me").status_code == 401


def test_revoking_a_user_signs_them_out_on_their_next_request(client, cognito, db_path):
    signed_in_approved(client, cognito, db_path)
    conn = webapp_db.init_db(db_path)
    webapp_db.set_approved(conn, user_named(db_path, "User 1")["id"], False)
    conn.close()

    assert client.get("/me").status_code == 401
    assert client.get("/protected").status_code == 401


def test_the_home_page_shows_who_is_signed_in(client, cognito, db_path):
    signed_in_approved(client, cognito, db_path)

    response = client.get("/")

    assert "signed in as <strong>User 1</strong>" in response.text
    assert 'action="/logout"' in response.text


def test_names_are_shown_as_text_never_as_html(client, cognito, db_path):
    cognito.name = "<script>alert(1)</script>"
    sign_in(client, cognito)
    approve(db_path, "<script>alert(1)</script>")
    sign_in(client, cognito)

    response = client.get("/protected")

    assert "<script>alert(1)</script>" not in response.text
    assert "&lt;script&gt;" in response.text


# -------------------------
# Signing out and forged posts
# -------------------------


def test_signing_out_ends_the_session_and_the_cognito_sign_in(client, cognito, db_path):
    signed_in_approved(client, cognito, db_path)
    old_cookie = client.cookies[sessions.COOKIE_NAME]

    response = client.post("/logout", headers=SAME_SITE)

    assert response.status_code == 303
    assert response.headers["location"].startswith(
        "https://example.auth.us-east-1.amazoncognito.com/logout?"
    )
    client.cookies.set(sessions.COOKIE_NAME, old_cookie)
    assert client.get("/me").status_code == 401


@pytest.mark.parametrize("headers", [{}, {"origin": "https://evil.example.net"}])
def test_a_sign_out_posted_from_another_site_is_refused(client, cognito, db_path, headers):
    signed_in_approved(client, cognito, db_path)

    response = client.post("/logout", headers=headers)

    assert response.status_code == 403
    assert client.get("/me").status_code == 200


# -------------------------
# Failing closed
# -------------------------


def test_the_app_refuses_to_start_without_its_cognito_settings(db_path):
    app = signin_prototype.create_app(
        {"paths": {"signin_db": str(db_path)}}, {**ENV, "COGNITO_CLIENT_SECRET": ""}
    )

    with pytest.raises(cognito_auth.SettingsError, match="COGNITO_CLIENT_SECRET"), TestClient(app):
        pass


def test_the_app_refuses_to_start_without_its_own_database_setting():
    app = signin_prototype.create_app({"paths": {}}, ENV)

    with pytest.raises(ConfigError, match="signin_db"), TestClient(app):
        pass


# -------------------------
# Request limits
# -------------------------


class Clock:
    def __init__(self):
        self.now = 1_000_040.0  # 20 seconds into a minute

    def __call__(self):
        return self.now


def limited_client(db_path, cognito, limits, env=ENV, peer="testclient", clock=None):
    app = signin_prototype.create_app(
        {"paths": {"signin_db": str(db_path)}, "rate_limits": limits},
        env,
        post_form=cognito.post_form,
        signing_key=cognito.signing_key,
        clock=clock or Clock(),
    )
    return TestClient(app, base_url=BASE, follow_redirects=False, client=(peer, 50000))


def test_too_many_sign_in_attempts_are_refused_before_reaching_cognito(db_path, cognito):
    calls = []
    real_post = cognito.post_form
    cognito.post_form = lambda *args: calls.append(args) or real_post(*args)
    with limited_client(db_path, cognito, {"login": {"per_client": 2}}) as client:
        state = start(client, cognito)
        assert client.get("/auth/callback", params={"state": state, "code": "c"}).status_code
        refused = client.get("/login")
        refused_callback = client.get("/auth/callback", params={"state": state, "code": "c"})

    assert refused.status_code == 429
    assert refused.headers["retry-after"] == "40"
    assert refused.text == "Too many requests. Please wait a minute and try again."
    assert "location" not in refused.headers
    assert refused_callback.status_code == 429
    assert len(calls) == 1  # only the allowed callback reached the token endpoint


def test_the_sign_in_limit_resets_after_a_minute(db_path, cognito):
    clock = Clock()
    with limited_client(db_path, cognito, {"login": {"per_client": 1}}, clock=clock) as client:
        assert client.get("/login").status_code == 303
        assert client.get("/login").status_code == 429
        clock.now += 40
        assert client.get("/login").status_code == 303


def test_a_client_with_too_many_refusals_is_turned_away_early(db_path, cognito):
    with limited_client(db_path, cognito, {"invalid_session": {"per_client": 3}}) as client:
        statuses = [client.get("/me").status_code for _ in range(5)]
        home = client.get("/")
        health = client.get("/health")

    assert statuses == [401, 401, 401, 429, 429]
    assert home.status_code == 429
    assert health.status_code == 200


def test_too_many_forged_posts_are_counted_and_turned_away(db_path, cognito):
    with limited_client(db_path, cognito, {"forbidden": {"per_client": 2}}) as client:
        statuses = [client.post("/logout").status_code for _ in range(4)]

    assert statuses == [403, 403, 429, 429]


def test_someone_with_a_session_cookie_is_not_turned_away_by_others_failures(db_path, cognito):
    with limited_client(db_path, cognito, {"invalid_session": {"per_client": 2}}) as client:
        signed_in_approved(client, cognito, db_path)
        session = client.cookies[sessions.COOKIE_NAME]
        client.cookies.clear()
        for _ in range(3):
            client.get("/me")  # someone else at the same address, not signed in
        assert client.get("/me").status_code == 429

        client.cookies.set(sessions.COOKIE_NAME, session)
        assert client.get("/me").status_code == 200


def test_behind_the_proxy_each_visitor_is_counted_by_their_own_address(db_path, cognito):
    env = {**ENV, "TRUSTED_CLIENT_IP_HEADER": "CF-Connecting-IP"}
    limits = {"login": {"per_client": 1}}
    with limited_client(db_path, cognito, limits, env=env, peer="127.0.0.1") as client:
        first = client.get("/login", headers={"CF-Connecting-IP": "203.0.113.5"})
        again = client.get("/login", headers={"CF-Connecting-IP": "203.0.113.5"})
        other = client.get("/login", headers={"CF-Connecting-IP": "203.0.113.6"})

    assert (first.status_code, again.status_code, other.status_code) == (303, 429, 303)


def test_a_visitor_cannot_dodge_the_limit_by_making_up_an_address_header(db_path, cognito):
    limits = {"login": {"per_client": 1}}
    with limited_client(db_path, cognito, limits, peer="198.51.100.7") as client:
        first = client.get("/login", headers={"CF-Connecting-IP": "203.0.113.5"})
        again = client.get("/login", headers={"CF-Connecting-IP": "203.0.113.6"})

    assert (first.status_code, again.status_code) == (303, 429)


def test_the_app_refuses_to_start_with_bad_limit_settings(db_path, cognito):
    with (
        pytest.raises(ConfigError, match="not a known category"),
        limited_client(db_path, cognito, {"logins": {"overall": 5}}),
    ):
        pass
