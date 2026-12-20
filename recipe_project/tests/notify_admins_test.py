"""Tests for the email about people waiting for approval (notify_admins.py). Nothing is sent."""

from datetime import UTC, datetime, timedelta

import pytest
from botocore.exceptions import ClientError

from astras_recipe_app import notify_admins, webapp_db

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
TOPIC = "arn:aws:sns:us-east-1:123456789012:alerts"


class FakeSns:
    def __init__(self):
        self.sent = []
        self.broken = False

    def publish(self, TopicArn, Subject, Message):
        if self.broken:
            raise ClientError({"Error": {"Code": "AuthorizationError"}}, "Publish")
        assert TopicArn == TOPIC
        assert len(Subject) < 100  # an SNS limit
        self.sent.append(Message)


@pytest.fixture
def sns():
    return FakeSns()


@pytest.fixture
def conn(tmp_path):
    connection = webapp_db.init_db(tmp_path / "webapp.db")
    yield connection
    connection.close()


def arrive(conn, number, name="Someone"):
    """A first sign-in; returns the new user's id."""
    return webapp_db.user_for_identity(conn, "issuer", f"sub-{number}", "a@example.com", name)["id"]


def test_the_admins_are_told_once_about_each_person(conn, sns):
    user_id = arrive(conn, 1)

    assert notify_admins.notify(conn, sns, TOPIC, NOW) == 1
    assert notify_admins.notify(conn, sns, TOPIC, NOW + timedelta(days=1)) == 0

    assert len(sns.sent) == 1
    assert "1 new person has" in sns.sent[0]
    assert f"approve {user_id}" in sns.sent[0]


def test_the_email_never_repeats_what_a_stranger_typed(conn, sns):
    arrive(conn, 1, "Click http://evil.example.net")

    notify_admins.notify(conn, sns, TOPIC, NOW)

    assert "evil" not in sns.sent[0]
    assert "@" not in sns.sent[0]


def test_more_arrivals_within_the_hour_share_the_next_email(conn, sns):
    arrive(conn, 1)
    notify_admins.notify(conn, sns, TOPIC, NOW)
    second, third = arrive(conn, 2), arrive(conn, 3)

    assert notify_admins.notify(conn, sns, TOPIC, NOW + timedelta(minutes=59)) == 0
    assert notify_admins.notify(conn, sns, TOPIC, NOW + timedelta(minutes=60)) == 2
    assert f"User number: {second}, {third}\n" in sns.sent[1]


def test_a_flood_of_accounts_makes_one_short_email(conn, sns):
    for number in range(50):
        arrive(conn, number)

    assert notify_admins.notify(conn, sns, TOPIC, NOW) == 50
    assert "50 new people have" in sns.sent[0]
    assert "and more" in sns.sent[0]
    assert len(sns.sent[0]) < 700


def test_nobody_is_announced_after_an_admin_has_dealt_with_them(conn, sns):
    approved, revoked = arrive(conn, 1), arrive(conn, 2)
    webapp_db.set_approved(conn, approved, True)
    webapp_db.set_approved(conn, revoked, True)
    webapp_db.set_approved(conn, revoked, False)

    assert notify_admins.notify(conn, sns, TOPIC, NOW) == 0

    arrive(conn, 3)  # approving someone doesn't hold up the next person's email
    assert notify_admins.notify(conn, sns, TOPIC, NOW) == 1


def test_a_failed_email_is_tried_again(conn, sns):
    arrive(conn, 1)
    sns.broken = True
    with pytest.raises(ClientError):
        notify_admins.notify(conn, sns, TOPIC, NOW)

    sns.broken = False
    assert notify_admins.notify(conn, sns, TOPIC, NOW + timedelta(minutes=5)) == 1


def test_a_database_from_before_this_gains_the_column(tmp_path, sns):
    path = tmp_path / "webapp.db"
    conn = webapp_db.init_db(path)
    arrive(conn, 1)
    conn.execute("ALTER TABLE users DROP COLUMN admin_told_at")
    conn.commit()
    conn.close()

    conn = webapp_db.init_db(path)
    assert notify_admins.notify(conn, sns, TOPIC, NOW) == 1
    conn.close()


@pytest.fixture
def command(tmp_path, sns, monkeypatch):
    path = tmp_path / "webapp.db"
    conn = webapp_db.init_db(path)
    arrive(conn, 1)
    conn.close()
    config = {"paths": {"webapp_db": str(path)}}
    monkeypatch.setattr(notify_admins, "load_config", lambda _path: config)
    monkeypatch.setattr(notify_admins, "configure_logging_from_config", lambda _config: None)
    monkeypatch.setattr(notify_admins.boto3, "client", lambda _name, **_options: sns)
    monkeypatch.setenv("ALERT_TOPIC_ARN", TOPIC)


def test_the_command_sends_the_email(command, sns):
    assert notify_admins.main() == 0
    assert len(sns.sent) == 1


def test_the_command_fails_plainly_without_a_topic(command, sns, monkeypatch, capsys):
    monkeypatch.setenv("ALERT_TOPIC_ARN", "")

    assert notify_admins.main() == 1
    assert "ALERT_TOPIC_ARN is not set" in capsys.readouterr().err
    assert sns.sent == []
