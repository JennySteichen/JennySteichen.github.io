"""
Back up the recipe app's database and photos to Amazon S3, and restore them.

On the server a timer runs `run` every night (deploy/README.md):

    python -m astras_recipe_app.backup run
    python -m astras_recipe_app.backup list
    python -m astras_recipe_app.backup restore --to <an empty folder>

Add --prototype (before the command) for the sign-in prototype's database.

What is kept, in a private bucket made from deploy/backup-bucket.yaml:

- `db/<time>.db.gz`: the whole database, every night, checked before it is sent. The bucket
  deletes each after 30 days.
- `photos/<file>`: each photo once, not once a night. The bucket deletes a photo 45 days after
  it was last sent, so one that is still in use is sent again every PHOTO_REFRESH_DAYS. A photo
  deleted from the app is gone from the backups within 45 days, and every database backup that
  is kept still has its photos.

The photos are sent before the database, so a database in the bucket always has its photos
there too. The last step reports the success to CloudWatch; an alarm there emails the admins
when no success arrives for over a day, so a server that is down can't hide a missed backup.

The server's key (BACKUP_BUCKET and the AWS_... settings, in backup.env) can only add files and
list them. It can't read or delete a backup. `list` and `restore` ask for a different key, which
an admin makes for the occasion and then deletes.
"""

import argparse
import getpass
import gzip
import logging
import os
import shutil
import sys
import tempfile
import zlib
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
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

DB_PREFIX = "db/"
PHOTO_PREFIX = "photos/"
DB_SUFFIX = ".db.gz"
STAMP_FORMAT = "%Y-%m-%dT%H%M%SZ"
PHOTO_REFRESH_DAYS = 15  # the bucket keeps photos 45 days: 30 for the databases, plus this
METRIC_NAMESPACE = "FamilyRecipes"
METRIC_NAME = "BackupSucceeded"
_AWS_CONFIG = Config(
    connect_timeout=10, read_timeout=60, retries={"mode": "standard", "max_attempts": 5}
)


class BackupError(Exception):
    """A backup or restore can't go ahead; the message says why."""


def _objects(s3: Any, bucket: str, prefix: str) -> Iterator[dict[str, Any]]:
    """Everything in the bucket whose name starts with `prefix`."""
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        yield from page.get("Contents", [])


# -------------------------
# Backing up
# -------------------------


def _send_photos(s3: Any, bucket: str, names: list[str], upload_dir: Path, now: datetime) -> int:
    """Send the photos the bucket lacks or will delete soon. Returns how many were sent."""
    fresh_since = now - timedelta(days=PHOTO_REFRESH_DAYS)
    fresh = {
        item["Key"]
        for item in _objects(s3, bucket, PHOTO_PREFIX)
        if item["LastModified"] > fresh_since
    }
    sent = 0
    for name in names:
        key = PHOTO_PREFIX + Path(name).name
        if key in fresh:
            continue
        try:
            with (upload_dir / Path(name).name).open("rb") as photo:
                s3.put_object(Bucket=bucket, Key=key, Body=photo)
        except FileNotFoundError:
            logger.warning("Photo %s is missing from the server, so it was not backed up", name)
            continue
        sent += 1
    return sent


def run_backup(
    db_path: Path, s3: Any, cloudwatch: Any, bucket: str, now: datetime | None = None
) -> str:
    """Back up the database and its photos, then report the success.

    Args:
        db_path: The live database. Photos are in `uploads` beside it.
        s3, cloudwatch: The boto3 clients.
        bucket: The backup bucket's name.
        now: The current time; the clock when None.

    Returns:
        The name of the database backup in the bucket.

    Raises:
        FileNotFoundError: There is no database.
        webapp_db.DamagedDatabaseError: The copy failed SQLite's check. Nothing is sent.
    """
    started = now if now is not None else datetime.now(UTC)
    with tempfile.TemporaryDirectory() as folder:
        copy, packed = Path(folder) / "copy.db", Path(folder) / "copy.db.gz"
        webapp_db.copy_database(db_path, copy)
        conn = webapp_db.connect(copy)
        try:
            photos = webapp_db.list_photo_files(conn)
            recipes, users = webapp_db.count_recipes(conn), len(webapp_db.list_users(conn))
        finally:
            conn.close()
        sent = _send_photos(s3, bucket, photos, db_path.parent / "uploads", started)
        with copy.open("rb") as plain, gzip.open(packed, "wb") as zipped:
            shutil.copyfileobj(plain, zipped)
        key = f"{DB_PREFIX}{started.astimezone(UTC).strftime(STAMP_FORMAT)}{DB_SUFFIX}"
        with packed.open("rb") as body:
            s3.put_object(Bucket=bucket, Key=key, Body=body)
        size = packed.stat().st_size
    cloudwatch.put_metric_data(
        Namespace=METRIC_NAMESPACE,
        MetricData=[{"MetricName": METRIC_NAME, "Value": 1, "Unit": "Count"}],
    )
    logger.info(
        "Backed up %s recipes and %s users as %s (%s bytes), and sent %s of %s photos",
        recipes,
        users,
        key,
        size,
        sent,
        len(photos),
    )
    return key


# -------------------------
# Restoring
# -------------------------


def list_backups(s3: Any, bucket: str) -> list[str]:
    """The database backups in the bucket, newest first."""
    return sorted((item["Key"] for item in _objects(s3, bucket, DB_PREFIX)), reverse=True)


def _download(s3: Any, bucket: str, key: str, target: Path) -> None:
    with target.open("wb") as file:
        shutil.copyfileobj(s3.get_object(Bucket=bucket, Key=key)["Body"], file)


def restore(s3: Any, bucket: str, target_dir: Path, db_name: str, key: str | None = None) -> str:
    """Download a backup into an empty folder: the database, and its photos in `uploads`.

    It never touches the live database; deploy/README.md says how to put the copy in place.

    Args:
        s3: A boto3 client that may read the bucket.
        bucket: The backup bucket's name.
        target_dir: Where to put it; made if missing, and must be empty.
        db_name: What to call the database file.
        key: Which backup, as `list_backups` names it; the newest when None.

    Returns:
        A summary of what was restored, naming any photos that were not in the backup.

    Raises:
        BackupError: The folder isn't empty, or there is no such backup, or it is damaged.
        webapp_db.DamagedDatabaseError: The restored database failed SQLite's check.
    """
    if target_dir.exists() and any(target_dir.iterdir()):
        raise BackupError(f"{target_dir} is not empty. Restore into a new folder.")
    backups = list_backups(s3, bucket)
    if not backups:
        raise BackupError("There are no backups in the bucket.")
    chosen = key or backups[0]
    if chosen not in backups:
        raise BackupError(f"There is no backup called {chosen}.")

    uploads = target_dir / "uploads"
    uploads.mkdir(parents=True, exist_ok=True)
    database, packed = target_dir / db_name, target_dir / "download.db.gz"
    _download(s3, bucket, chosen, packed)
    try:
        with gzip.open(packed, "rb") as zipped, database.open("wb") as plain:
            shutil.copyfileobj(zipped, plain)
    except (gzip.BadGzipFile, EOFError, zlib.error) as error:
        raise BackupError(f"{chosen} is damaged. Try an older backup.") from error
    packed.unlink()
    webapp_db.check_database(database)

    available = {item["Key"] for item in _objects(s3, bucket, PHOTO_PREFIX)}
    missing = []
    conn = webapp_db.connect(database)
    try:
        photos = [Path(name).name for name in webapp_db.list_photo_files(conn)]
        recipes, users = webapp_db.count_recipes(conn), len(webapp_db.list_users(conn))
    finally:
        conn.close()
    for name in photos:
        if PHOTO_PREFIX + name in available:
            _download(s3, bucket, PHOTO_PREFIX + name, uploads / name)
        else:
            missing.append(name)
    summary = (
        f"Restored {chosen} into {target_dir}: {recipes} recipes, {users} users,"
        f" {len(photos) - len(missing)} of {len(photos)} photos."
    )
    if missing:
        summary += f"\nPhotos not in the backup: {', '.join(missing)}"
    return summary


# -------------------------
# The command
# -------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--prototype",
        action="store_true",
        help="use the sign-in prototype's database (paths.signin_db)",
    )
    parser.add_argument("--bucket", help="the backup bucket; BACKUP_BUCKET when left out")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run", help="back up now")
    commands.add_parser("list", help="list the database backups, newest first")
    restoring = commands.add_parser("restore", help="download a backup into an empty folder")
    restoring.add_argument("--to", type=Path, required=True, help="the folder to restore into")
    restoring.add_argument("--backup", help="which one, as `list` shows it; the newest if left out")
    return parser


def _ask_for_key() -> dict[str, str]:
    """The restore key, typed in by the admin so that it is never stored on the server."""
    print("Use the restore user's access key, not the server's.", file=sys.stderr)
    return {
        "aws_access_key_id": input("Access key ID: ").strip(),
        "aws_secret_access_key": getpass.getpass("Secret access key (not shown): ").strip(),
    }


def _run(args: argparse.Namespace) -> None:
    config = load_config(DEFAULT_CONFIG_PATH)
    configure_logging_from_config(config)
    db_path = require_path(config, "signin_db" if args.prototype else "webapp_db")
    bucket = args.bucket or os.environ.get("BACKUP_BUCKET", "").strip()
    if not bucket:
        raise BackupError("Name the bucket with --bucket or BACKUP_BUCKET.")
    region = os.environ.get("AWS_REGION", "").strip() or "us-east-1"
    options: dict[str, Any] = {"region_name": region, "config": _AWS_CONFIG}
    if args.command == "run":
        run_backup(
            db_path, boto3.client("s3", **options), boto3.client("cloudwatch", **options), bucket
        )
        return
    s3 = boto3.client("s3", **options, **_ask_for_key())
    if args.command == "list":
        print("\n".join(list_backups(s3, bucket)) or "There are no backups in the bucket.")
    else:
        print(restore(s3, bucket, args.to, db_path.name, args.backup))


def main(argv: list[str] | None = None) -> int:
    """Run one command (see the module docstring). Returns the exit code."""
    args = _parser().parse_args(argv)
    try:
        _run(args)
    except (
        BackupError,
        ConfigError,
        webapp_db.DamagedDatabaseError,
        BotoCoreError,
        ClientError,
        OSError,
    ) as error:
        print(f"The {args.command} command failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
