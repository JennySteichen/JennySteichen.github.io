"""Tests for the signed sign-in cookie (auth.py)."""

import pytest

from astras_recipe_app import auth
from astras_recipe_app.config_utils import ConfigError

SECRET = b"secret-one"


def test_a_cookie_made_for_a_user_reads_back_as_that_user():
    assert auth.read_session(auth.make_session(7, SECRET), SECRET) == 7


@pytest.mark.parametrize(
    "cookie",
    [None, "", "7", "7.", "7.abc", "x.abc", "-1.abc", ".abc", "7.8.9"],
)
def test_a_missing_or_malformed_cookie_is_nobody(cookie):
    assert auth.read_session(cookie, SECRET) is None


def test_a_cookie_edited_to_another_user_is_refused():
    _, _, mac = auth.make_session(7, SECRET).partition(".")

    assert auth.read_session(f"8.{mac}", SECRET) is None


def test_a_cookie_signed_with_another_key_is_refused():
    assert auth.read_session(auth.make_session(7, b"another"), SECRET) is None


def test_each_new_secret_is_different():
    assert auth.new_secret() != auth.new_secret()


# -------------------------
# Which sign-in the app uses
# -------------------------


@pytest.mark.parametrize("mode", ["dev", "cognito"])
def test_the_sign_in_mode_comes_from_the_config(mode):
    env = {"APP_BASE_URL": "http://localhost:8000/"}

    assert auth.sign_in_mode({"auth": {"mode": mode}}, env) == mode
    assert auth.sign_in_mode({"auth": {"mode": mode}}, {}) == mode


@pytest.mark.parametrize("config", [{}, {"auth": None}, {"auth": {}}, {"auth": {"mode": "Dev"}}])
def test_a_missing_or_unknown_sign_in_mode_is_an_error(config):
    with pytest.raises(ConfigError, match="auth.mode must be"):
        auth.sign_in_mode(config, {})


@pytest.mark.parametrize(
    "env",
    [
        {"APP_BASE_URL": "https://recipes.example.com"},
        {"APP_BASE_URL": "http://localhost.example.com"},
        {"APP_BASE_URL": "http://localhost:8000", "TRUSTED_CLIENT_IP_HEADER": "CF-Connecting-IP"},
    ],
)
def test_the_stand_in_is_refused_with_a_servers_settings(env):
    with pytest.raises(ConfigError, match="has no passwords"):
        auth.sign_in_mode({"auth": {"mode": "dev"}}, env)
    assert auth.sign_in_mode({"auth": {"mode": "cognito"}}, env) == "cognito"
