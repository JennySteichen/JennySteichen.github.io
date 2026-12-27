"""Tests for signing in through Cognito (cognito_auth.py). No network: a test key stands in
for the user pool's signing key, and the code exchange is a fake."""

import base64
import hashlib
import io
import json
import time
from email.message import Message
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from astras_recipe_app import cognito_auth

ENV = {
    "AWS_REGION": "us-east-1",
    "COGNITO_USER_POOL_ID": "us-east-1_Example",
    "COGNITO_CLIENT_ID": "client-123",
    "COGNITO_CLIENT_SECRET": "client-secret-value",
    "COGNITO_DOMAIN": "https://example.auth.us-east-1.amazoncognito.com/",
    "APP_BASE_URL": "https://recipes.example.com/",
    "SESSION_SECRET": "s" * 40,
}
ISSUER = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_Example"
NOW = 1_800_000_000.0

POOL_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def settings():
    return cognito_auth.settings_from_env(ENV)


def pool_key(_token):
    return POOL_KEY.public_key()


def id_token(nonce, key=POOL_KEY, algorithm="RS256", leave_out=(), **changes):
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": "client-123",
        "sub": "sub-1",
        "token_use": "id",
        "nonce": nonce,
        "email": "user1@example.com",
        "name": "User 1",
        "iat": now,
        "exp": now + 3600,
        **changes,
    }
    for claim in leave_out:
        del claims[claim]
    return jwt.encode(claims, key, algorithm=algorithm, headers={"kid": "key-1"})


def started(settings):
    """A sign-in started now: (Cognito address, login cookie, the state it holds)."""
    url, cookie = cognito_auth.start_login(settings, NOW)
    login = cognito_auth.read_login_state(settings, cookie, NOW)
    assert login is not None
    return url, cookie, login


class FakeTokenEndpoint:
    """Stands in for Cognito's /oauth2/token, recording what was sent."""

    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def __call__(self, url, data, headers):
        self.calls.append((url, data, headers))
        return self.reply


# -------------------------
# Settings
# -------------------------


def test_settings_are_read_from_the_environment(settings):
    assert settings.issuer == ISSUER
    assert settings.jwks_url == ISSUER + "/.well-known/jwks.json"
    assert settings.domain == "https://example.auth.us-east-1.amazoncognito.com"
    assert settings.redirect_uri == "https://recipes.example.com/auth/callback"
    assert settings.secure_cookies


def test_the_secrets_never_appear_when_settings_are_printed(settings):
    shown = repr(settings)

    assert "client-secret-value" not in shown
    assert "s" * 40 not in shown


def test_missing_settings_are_all_named(monkeypatch):
    env = {**ENV, "COGNITO_CLIENT_SECRET": "  "}
    del env["SESSION_SECRET"]

    with pytest.raises(cognito_auth.SettingsError) as error:
        cognito_auth.settings_from_env(env)

    assert "COGNITO_CLIENT_SECRET" in str(error.value)
    assert "SESSION_SECRET" in str(error.value)


@pytest.mark.parametrize(
    "name, value, message",
    [
        ("COGNITO_DOMAIN", "http://example.auth.us-east-1.amazoncognito.com", "https"),
        ("APP_BASE_URL", "http://recipes.example.com", "https"),
        ("APP_BASE_URL", "http://localhost.example.com", "https"),
        ("COGNITO_USER_POOL_ID", "us-west-2_Example", "not in AWS_REGION"),
        ("SESSION_SECRET", "too-short", "at least"),
    ],
)
def test_unsafe_settings_are_refused(name, value, message):
    with pytest.raises(cognito_auth.SettingsError, match=message):
        cognito_auth.settings_from_env({**ENV, name: value})


@pytest.mark.parametrize("base_url", ["http://localhost", "http://localhost:8000"])
def test_localhost_may_use_plain_http_without_secure_cookies(base_url):
    settings = cognito_auth.settings_from_env({**ENV, "APP_BASE_URL": base_url})

    assert settings.redirect_uri == base_url + "/auth/callback"
    assert not settings.secure_cookies


# -------------------------
# Starting a sign-in
# -------------------------


def test_the_sign_in_address_asks_for_a_code_with_pkce(settings):
    url, _cookie, login = started(settings)

    parts = urlsplit(url)
    query = {name: values[0] for name, values in parse_qs(parts.query).items()}
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == (
        "https://example.auth.us-east-1.amazoncognito.com/oauth2/authorize"
    )
    assert query["response_type"] == "code"
    assert query["client_id"] == "client-123"
    assert query["redirect_uri"] == "https://recipes.example.com/auth/callback"
    assert query["scope"] == "openid email profile"
    assert (query["state"], query["nonce"]) == (login.state, login.nonce)
    expected = base64.urlsafe_b64encode(hashlib.sha256(login.code_verifier.encode()).digest())
    assert query["code_challenge"] == expected.rstrip(b"=").decode()
    assert query["code_challenge_method"] == "S256"
    assert 43 <= len(login.code_verifier) <= 128


def test_every_sign_in_gets_fresh_values(settings):
    first, second = started(settings)[2], started(settings)[2]

    assert first.state != second.state
    assert first.nonce != second.nonce
    assert first.code_verifier != second.code_verifier


def test_the_login_cookie_lasts_ten_minutes(settings):
    _url, cookie, _login = started(settings)

    assert cognito_auth.read_login_state(settings, cookie, NOW + 600) is not None
    assert cognito_auth.read_login_state(settings, cookie, NOW + 601) is None
    assert cognito_auth.read_login_state(settings, cookie, NOW - 61) is None  # from the future


def test_a_login_cookie_that_was_edited_or_made_elsewhere_is_refused(settings):
    _url, cookie, login = started(settings)
    other = cognito_auth.settings_from_env({**ENV, "SESSION_SECRET": "t" * 40})

    edited = cookie.replace(login.state, "attacker-state")

    assert cognito_auth.read_login_state(settings, edited, NOW) is None
    assert cognito_auth.read_login_state(other, cookie, NOW) is None


@pytest.mark.parametrize("cookie", [None, "", "nonsense", ".", "a.b"])
def test_a_missing_or_malformed_login_cookie_is_refused(settings, cookie):
    assert cognito_auth.read_login_state(settings, cookie, NOW) is None


def test_a_signed_login_cookie_in_the_wrong_shape_is_refused(settings):
    payload = "only.three.parts"
    cookie = f"{payload}.{cognito_auth._login_mac(settings, payload)}"

    assert cognito_auth.read_login_state(settings, cookie, NOW) is None


def test_the_login_cookie_is_http_only_and_short_lived(settings):
    assert cognito_auth.login_cookie_settings(settings) == {
        "key": "family_recipes_login",
        "httponly": True,
        "samesite": "lax",
        "secure": True,
        "max_age": 600,
        "path": "/",
    }


# -------------------------
# Finishing a sign-in
# -------------------------


def test_a_good_sign_in_returns_the_verified_identity(settings):
    _url, _cookie, login = started(settings)
    endpoint = FakeTokenEndpoint({"id_token": id_token(login.nonce), "access_token": "x"})

    identity = cognito_auth.finish_login(
        settings, login, login.state, "code-1", post_form=endpoint, signing_key=pool_key
    )

    assert identity == cognito_auth.Identity(ISSUER, "sub-1", "user1@example.com", "User 1")
    [(url, data, headers)] = endpoint.calls
    assert url == "https://example.auth.us-east-1.amazoncognito.com/oauth2/token"
    assert data == {
        "grant_type": "authorization_code",
        "client_id": "client-123",
        "code": "code-1",
        "redirect_uri": "https://recipes.example.com/auth/callback",
        "code_verifier": login.code_verifier,
    }
    expected = base64.b64encode(b"client-123:client-secret-value").decode()
    assert headers["Authorization"] == f"Basic {expected}"


def test_an_identity_without_email_or_name_has_blanks(settings):
    _url, _cookie, login = started(settings)
    token = id_token(login.nonce, leave_out=("email", "name"))

    identity = cognito_auth.finish_login(
        settings,
        login,
        login.state,
        "code-1",
        post_form=FakeTokenEndpoint({"id_token": token}),
        signing_key=pool_key,
    )

    assert (identity.email, identity.name) == ("", "")


@pytest.mark.parametrize(
    "case, message",
    [
        ("cognito_error", "didn't work"),
        ("no_login", "took too long"),
        ("wrong_state", "took too long"),
        ("no_state", "took too long"),
        ("no_code", "didn't work"),
        ("no_id_token", "didn't work"),
    ],
)
def test_a_sign_in_that_does_not_match_is_refused_before_trusting_anything(settings, case, message):
    _url, _cookie, login = started(settings)
    endpoint = FakeTokenEndpoint({} if case == "no_id_token" else {"id_token": "unused"})
    args = {
        "cognito_error": (login, login.state, None, "access_denied"),
        "no_login": (None, login.state, "code-1", None),
        "wrong_state": (login, "other-state", "code-1", None),
        "no_state": (login, None, "code-1", None),
        "no_code": (login, login.state, None, None),
        "no_id_token": (login, login.state, "code-1", None),
    }[case]

    with pytest.raises(cognito_auth.LoginError, match=message):
        cognito_auth.finish_login(settings, *args, post_form=endpoint, signing_key=pool_key)

    exchanged = case == "no_id_token"
    assert len(endpoint.calls) == (1 if exchanged else 0)


@pytest.mark.parametrize(
    "case",
    [
        "other_key",
        "wrong_issuer",
        "wrong_audience",
        "expired",
        "access_token",
        "wrong_nonce",
        "no_subject",
        "no_nonce",
        "no_token_use",
        "symmetric_algorithm",
        "unsigned",
    ],
)
def test_an_id_token_that_fails_any_check_is_refused(settings, case):
    _url, _cookie, login = started(settings)
    nonce = login.nonce
    token = {
        "other_key": lambda: id_token(nonce, key=OTHER_KEY),
        "wrong_issuer": lambda: id_token(nonce, iss=ISSUER + "-other"),
        "wrong_audience": lambda: id_token(nonce, aud="other-client"),
        "expired": lambda: id_token(nonce, exp=int(time.time()) - 3600),
        "access_token": lambda: id_token(nonce, token_use="access"),
        "wrong_nonce": lambda: id_token("other-nonce"),
        "no_subject": lambda: id_token(nonce, leave_out=("sub",)),
        "no_nonce": lambda: id_token(nonce, leave_out=("nonce",)),
        "no_token_use": lambda: id_token(nonce, leave_out=("token_use",)),
        "symmetric_algorithm": lambda: id_token(nonce, key="x" * 32, algorithm="HS256"),
        "unsigned": lambda: id_token(nonce, key=None, algorithm="none"),
    }[case]()

    with pytest.raises(cognito_auth.LoginError):
        cognito_auth.finish_login(
            settings,
            login,
            login.state,
            "code-1",
            post_form=FakeTokenEndpoint({"id_token": token}),
            signing_key=pool_key,
        )


def test_the_sign_out_address_returns_to_the_app(settings):
    url = cognito_auth.logout_url(settings)

    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == (
        "https://example.auth.us-east-1.amazoncognito.com/logout"
    )
    assert parse_qs(parts.query) == {
        "client_id": ["client-123"],
        "logout_uri": ["https://recipes.example.com/"],
    }


# -------------------------
# Talking to Cognito (with the network replaced)
# -------------------------


def test_the_code_exchange_posts_the_form_and_reads_the_json(monkeypatch):
    sent = {}

    def fake_urlopen(request, timeout):
        sent.update(url=request.full_url, body=request.data, method=request.method, timeout=timeout)
        return io.BytesIO(b'{"id_token": "abc"}')

    monkeypatch.setattr(cognito_auth, "urlopen", fake_urlopen)

    reply = cognito_auth._post_form("https://example.com/token", {"a": "1 2"}, {"X": "y"})

    assert reply == {"id_token": "abc"}
    assert sent == {
        "url": "https://example.com/token",
        "body": b"a=1+2",
        "method": "POST",
        "timeout": cognito_auth.HTTP_TIMEOUT_SECONDS,
    }


@pytest.mark.parametrize(
    "failure",
    [
        HTTPError(
            "https://example.com", 400, "Bad", Message(), io.BytesIO(b'{"error": "invalid_grant"}')
        ),
        HTTPError("https://example.com", 500, "Oops", Message(), io.BytesIO(b"not json")),
        URLError("no route"),
        TimeoutError(),
    ],
)
def test_a_failed_code_exchange_is_a_login_error(monkeypatch, failure, caplog):
    def fake_urlopen(_request, timeout):
        raise failure

    monkeypatch.setattr(cognito_auth, "urlopen", fake_urlopen)

    with pytest.raises(cognito_auth.LoginError):
        cognito_auth._post_form("https://example.com/token", {}, {})

    assert "Cognito" in caplog.text


@pytest.mark.parametrize("body", [b"not json", b'["a list"]'])
def test_a_code_exchange_reply_that_is_not_a_json_object_is_refused(monkeypatch, body):
    monkeypatch.setattr(cognito_auth, "urlopen", lambda _request, timeout: io.BytesIO(body))

    with pytest.raises(cognito_auth.LoginError):
        cognito_auth._post_form("https://example.com/token", {}, {})


def test_the_pool_keys_are_fetched_through_one_cached_client(settings, monkeypatch):
    made = []

    class FakeKeyClient:
        def __init__(self, url, **options):
            made.append((url, options))

        def get_signing_key_from_jwt(self, token):
            return jwt.PyJWK.from_dict(
                json.loads(RSAAlgorithm.to_jwk(POOL_KEY.public_key())),
                algorithm="RS256",
            )

    monkeypatch.setattr(cognito_auth.jwt, "PyJWKClient", FakeKeyClient)
    monkeypatch.setattr(cognito_auth, "_key_clients", {})
    _url, _cookie, login = started(settings)

    for _ in range(2):
        claims = cognito_auth.verify_id_token(settings, id_token(login.nonce), login.nonce)
        assert claims["sub"] == "sub-1"

    assert len(made) == 1
    url, options = made[0]
    assert url == ISSUER + "/.well-known/jwks.json"
    assert options["cache_keys"] is True
    assert options["timeout"] == cognito_auth.HTTP_TIMEOUT_SECONDS
