"""
Email the admins when someone new has signed in and is waiting for approval.

On the server a timer runs this every few minutes (deploy/README.md):

    python -m astras_recipe_app.notify_admins

It sends through the same Amazon SNS topic as the backup alerts (ALERT_TOPIC_ARN in
backup.env). The web app doesn't send it, because the web app has no AWS key.

Each person is announced once, and everyone waiting goes in one email. There is at most one
email per MIN_HOURS_BETWEEN_EMAILS, so a stranger making accounts can't flood the admins; the
next email covers anyone who arrived in between. It gives user numbers, not names or email
addresses: strangers choose those, and could write something misleading in them.
"""

import logging
import os
import sys
from datetime import UTC, datetime, timedelta
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from astras_recipe_app import webapp_db
from astras_recipe_app.config_utils import (
    DEFAULT_CONFIG_PATH,
    ConfigError,
    load_config,
    require_path,
)
from astras_recipe_app.logging_utils import configure_logging_from_config

logger = logging.getLogger(__name__)

TOPIC_ENV = "ALERT_TOPIC_ARN"
MIN_HOURS_BETWEEN_EMAILS = 1
MAX_NUMBERS_LISTED = 20
SUBJECT = "Family Recipes: someone is waiting for approval"


def message_for(user_ids: list[int]) -> str:
    """The email's text for these waiting users."""
    count = len(user_ids)
    who = "1 new person has" if count == 1 else f"{count} new people have"
    numbers = ", ".join(str(user_id) for user_id in user_ids[:MAX_NUMBERS_LISTED])
    more = ", and more" if count > MAX_NUMBERS_LISTED else ""
    return (
        f"{who} signed in to Family Recipes and can't see any recipes until you approve them.\n\n"
        f"User number: {numbers}{more}\n\n"
        "On the server, see who it is, then approve them by number:\n\n"
        "    sudo family-recipes-users pending\n"
        f"    sudo family-recipes-users approve {user_ids[0]}\n\n"
        "If you don't recognize the email address shown there, do nothing. They stay locked out."
    )


def notify(conn: webapp_db.Connection, sns: Any, topic: str, now: datetime | None = None) -> int:
    """Email the admins about anyone waiting who hasn't been announced yet.

    Args:
        conn: The recipe app's database.
        sns: A boto3 SNS client.
        topic: The topic's ARN.
        now: The current time; the clock when None.

    Returns:
        How many people the email was about; 0 when none was sent.
    """
    moment = (now if now is not None else datetime.now(UTC)).astimezone(UTC)
    waiting = webapp_db.list_unannounced_users(conn)
    if not waiting:
        return 0
    last = webapp_db.last_announcement(conn)
    wait = timedelta(hours=MIN_HOURS_BETWEEN_EMAILS)
    if last and moment - datetime.fromisoformat(last).astimezone(UTC) < wait:
        return 0
    sns.publish(TopicArn=topic, Subject=SUBJECT, Message=message_for(waiting))
    # Only after it was sent: if sending fails, the next run tries again.
    webapp_db.mark_announced(conn, waiting, moment.isoformat(timespec="seconds"))
    logger.info("Told the admins about %s waiting for approval", len(waiting))
    return len(waiting)


def _run() -> None:
    config = load_config(DEFAULT_CONFIG_PATH)
    configure_logging_from_config(config)
    topic = os.environ.get(TOPIC_ENV, "").strip()
    if not topic:
        raise ConfigError(f"{TOPIC_ENV} is not set")
    conn = webapp_db.init_db(require_path(config, "webapp_db"))
    try:
        sns = boto3.client(
            "sns",
            region_name=os.environ.get("AWS_REGION", "").strip() or "us-east-1",
            config=Config(connect_timeout=10, read_timeout=20),
        )
        notify(conn, sns, topic)
    finally:
        conn.close()


def main() -> int:
    """Check once (see the module docstring). Returns the exit code."""
    try:
        _run()
    except (ConfigError, BotoCoreError, ClientError, OSError) as error:
        print(f"Telling the admins failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
