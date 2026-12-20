"""Tests for the signed sign-in cookie (auth.py)."""

import pytest

from astras_recipe_app import auth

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
