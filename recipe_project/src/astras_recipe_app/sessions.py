"""
Sessions: how a signed-in person is remembered between requests.

Signing in creates a session: a long random value goes in the person's cookie, and only its
SHA-256 hash is stored (webapp_db's `sessions` table), so a copy of the database can't be
used to sign in. A session lasts SESSION_DAYS, then the person signs in again. Every request
looks the session up and checks that it hasn't expired and that the person is **still
approved**, without asking Cognito, so revoking someone takes effect on their next click.

Signing out deletes the session. Taking someone's approval away (manage_users revoke) deletes
all of theirs.

Times are UTC, to the second, so they compare correctly as text in SQLite. Every function
takes the current time as an argument, defaulting to the clock, so tests never need the real
clock.
"""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from astras_recipe_app import webapp_db

COOKIE_NAME = "family_recipes_session"  # not the stand-in sign-in's cookie name
SESSION_DAYS = 14
_TOKEN_BYTES = 32  # 256 random bits: far too many to guess


def _now(now: datetime | None) -> datetime:
    return now if now is not None else datetime.now(UTC)


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(conn: webapp_db.Connection, user_id: int, now: datetime | None = None) -> str:
    """Sign a user in: store a new session and return the value for their cookie.

    The caller checks that the user is approved first; an unapproved user's session would
    never be accepted anyway.
    """
    token = secrets.token_urlsafe(_TOKEN_BYTES)
    started = _now(now)
    webapp_db.add_session(
        conn,
        _hash(token),
        user_id,
        _stamp(started),
        _stamp(started + timedelta(days=SESSION_DAYS)),
    )
    return token


def current_user(
    conn: webapp_db.Connection, token: str | None, now: datetime | None = None
) -> webapp_db.Row | None:
    """The signed-in user for a cookie value, or None.

    None when there is no cookie, the session is unknown or expired, or the user is no
    longer approved.
    """
    if not token:
        return None
    return webapp_db.session_user(conn, _hash(token), _stamp(_now(now)))


def end_session(conn: webapp_db.Connection, token: str | None) -> None:
    """Sign out: forget this cookie's session. Safe to call with no cookie or an unknown one."""
    if token:
        webapp_db.delete_session(conn, _hash(token))


def cookie_settings(secure: bool) -> dict[str, Any]:
    """The keyword arguments for setting the session cookie on a response.

    HttpOnly keeps page scripts from reading it, SameSite=Lax keeps other sites' forms from
    sending it, and `secure` (true whenever the app is served over https) keeps it off plain
    http. It expires with the session.
    """
    return {
        "key": COOKIE_NAME,
        "httponly": True,
        "samesite": "lax",
        "secure": secure,
        "max_age": SESSION_DAYS * 24 * 60 * 60,
        "path": "/",
    }
