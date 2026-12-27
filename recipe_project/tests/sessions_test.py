"""Tests for sessions (sessions.py) and their storage in webapp_db."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from astras_recipe_app import sessions, webapp_db

POOL = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_example"
NOON = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


@pytest.fixture
def conn(tmp_path):
    connection = webapp_db.init_db(tmp_path / "app.db")
    yield connection
    connection.close()


def approved_user(conn, subject="sub-1"):
    user_id = webapp_db.user_for_identity(conn, POOL, subject, f"{subject}@example.com")["id"]
    webapp_db.set_approved(conn, user_id, True)
    return user_id


def test_a_new_session_signs_the_user_in(conn):
    user_id = approved_user(conn)

    token = sessions.start_session(conn, user_id, NOON)

    user = sessions.current_user(conn, token, NOON + timedelta(minutes=5))
    assert user is not None
    assert user["id"] == user_id


def test_only_a_hash_of_the_cookie_value_is_stored(conn):
    token = sessions.start_session(conn, approved_user(conn), NOON)

    stored = [row["token_hash"] for row in conn.execute("SELECT token_hash FROM sessions")]

    assert len(stored) == 1
    assert token not in stored[0]
    assert len(token) >= 40


def test_every_session_gets_a_different_cookie_value(conn):
    user_id = approved_user(conn)

    tokens = {sessions.start_session(conn, user_id, NOON) for _ in range(5)}

    assert len(tokens) == 5


@pytest.mark.parametrize("token", [None, "", "not-a-session"])
def test_a_missing_or_unknown_cookie_is_nobody(conn, token):
    sessions.start_session(conn, approved_user(conn), NOON)

    assert sessions.current_user(conn, token, NOON) is None


def test_a_session_lasts_fourteen_days(conn):
    token = sessions.start_session(conn, approved_user(conn), NOON)
    ends = NOON + timedelta(days=sessions.SESSION_DAYS)

    assert sessions.current_user(conn, token, ends - timedelta(seconds=1)) is not None
    assert sessions.current_user(conn, token, ends) is None


def test_expired_sessions_are_cleared_when_someone_signs_in(conn):
    user_id = approved_user(conn)
    sessions.start_session(conn, user_id, NOON)

    later = NOON + timedelta(days=sessions.SESSION_DAYS + 1)
    sessions.start_session(conn, user_id, later)

    assert conn.execute("SELECT COUNT(*) AS n FROM sessions").fetchone()["n"] == 1


def test_signing_out_ends_only_that_session(conn):
    user_id = approved_user(conn)
    laptop = sessions.start_session(conn, user_id, NOON)
    phone = sessions.start_session(conn, user_id, NOON)

    sessions.end_session(conn, laptop)

    assert sessions.current_user(conn, laptop, NOON) is None
    assert sessions.current_user(conn, phone, NOON) is not None


@pytest.mark.parametrize("token", [None, "", "not-a-session"])
def test_signing_out_without_a_session_is_harmless(conn, token):
    phone = sessions.start_session(conn, approved_user(conn), NOON)

    sessions.end_session(conn, token)

    assert sessions.current_user(conn, phone, NOON) is not None


def test_revoking_approval_signs_the_user_out_everywhere(conn):
    user_id = approved_user(conn)
    other_id = approved_user(conn, "sub-2")
    laptop = sessions.start_session(conn, user_id, NOON)
    phone = sessions.start_session(conn, user_id, NOON)
    other = sessions.start_session(conn, other_id, NOON)

    webapp_db.set_approved(conn, user_id, False)

    assert sessions.current_user(conn, laptop, NOON) is None
    assert sessions.current_user(conn, phone, NOON) is None
    assert sessions.current_user(conn, other, NOON) is not None
    webapp_db.set_approved(conn, user_id, True)
    assert sessions.current_user(conn, laptop, NOON) is None  # approving again doesn't revive it


def test_an_unapproved_user_is_never_signed_in(conn):
    user_id = webapp_db.user_for_identity(conn, POOL, "sub-1", "a@example.com")["id"]

    token = sessions.start_session(conn, user_id, NOON)

    assert sessions.current_user(conn, token, NOON) is None


def test_ending_all_of_a_users_sessions_counts_them(conn):
    user_id = approved_user(conn)
    token = sessions.start_session(conn, user_id, NOON)
    sessions.start_session(conn, user_id, NOON)

    assert webapp_db.delete_user_sessions(conn, user_id) == 2
    assert sessions.current_user(conn, token, NOON) is None


def test_deleting_a_user_by_linking_removes_their_sessions(conn):
    existing = webapp_db.get_or_create_user(conn, "User 1")
    newcomer = approved_user(conn)
    sessions.start_session(conn, newcomer, NOON)

    webapp_db.link_identity(conn, newcomer, existing)

    assert conn.execute("SELECT COUNT(*) AS n FROM sessions").fetchone()["n"] == 0


def test_times_are_stored_in_utc_to_the_second(conn):
    eastern = datetime(2026, 12, 18, 2, 0, 0, 123456, tzinfo=timezone(timedelta(hours=-5)))
    sessions.start_session(conn, approved_user(conn), eastern)

    row = conn.execute("SELECT created_at, expires_at FROM sessions").fetchone()

    assert row["created_at"] == "2026-12-18T07:00:00+00:00"
    assert row["expires_at"] == "2027-01-01T07:00:00+00:00"


@pytest.mark.parametrize("secure", [True, False])
def test_the_cookie_is_http_only_same_site_lax_and_lasts_as_long_as_the_session(secure):
    settings = sessions.cookie_settings(secure)

    assert settings == {
        "key": sessions.COOKIE_NAME,
        "httponly": True,
        "samesite": "lax",
        "secure": secure,
        "max_age": 14 * 24 * 60 * 60,
        "path": "/",
    }
