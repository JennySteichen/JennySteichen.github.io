"""
Who is making a request: the signed cookie that remembers a person.

This is the STAND-IN sign-in. In `dev` mode (`auth.mode: dev` in config.yaml) the
login page lists the users and anyone may pick one, with no password. That is for
running the app on your own computer only, bound to 127.0.0.1. Any other mode, or
none, means nobody can sign in, so a deployed copy cannot be used by mistake.
Amazon Cognito replaces it, and only the login routes in webapp.py change: the rest
of the app asks for "the current user" and doesn't care how they were identified.

The cookie holds the user's id and an HMAC of it under a secret made when the app
starts, so it can't be forged or edited, and every restart signs everyone out.
"""

import hashlib
import hmac
import secrets

COOKIE_NAME = "recipe_session"
DEV_MODE = "dev"


class NotSignedIn(Exception):
    """The request has no valid sign-in; the app sends the person to the login page."""


def new_secret() -> bytes:
    """A fresh random key for signing cookies."""
    return secrets.token_bytes(32)


def _mac(user_id: int, secret: bytes) -> str:
    return hmac.new(secret, str(user_id).encode(), hashlib.sha256).hexdigest()


def make_session(user_id: int, secret: bytes) -> str:
    """The cookie value for a signed-in user."""
    return f"{user_id}.{_mac(user_id, secret)}"


def read_session(cookie: str | None, secret: bytes) -> int | None:
    """The user id in a cookie value, or None when it is missing, damaged or not ours."""
    if not cookie:
        return None
    user_part, _, mac = cookie.partition(".")
    if not user_part.isdigit():
        return None
    user_id = int(user_part)
    return user_id if hmac.compare_digest(mac, _mac(user_id, secret)) else None
