"""
Deleting uploaded photos once they are too old.

A photo is only needed until its owner has checked the recipe read from it, and photos take
far more room than recipes. So each is deleted `photo_days` days after it was uploaded
(config.yaml), and the recipe stays. The pages that tell people this read the same setting.

The web app checks when it starts and then every hour. Copies in the backups last longer: see
backup.py.
"""

import asyncio
import contextlib
import logging
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from astras_recipe_app import webapp_db
from astras_recipe_app.config_utils import ConfigError

logger = logging.getLogger(__name__)

DEFAULT_PHOTO_DAYS = 15
CHECK_SECONDS = 60 * 60


def photo_days(config: Mapping[str, Any]) -> int:
    """How many days an uploaded photo is kept: `photo_days` in the config, or the default.

    Raises:
        ConfigError: It isn't a whole number above 0.
    """
    days = config.get("photo_days", DEFAULT_PHOTO_DAYS)
    if not isinstance(days, int) or isinstance(days, bool) or days < 1:
        raise ConfigError("photo_days must be a whole number of days above 0")
    return days


def delete_old_photos(
    db_path: str | Path, upload_dir: Path, days: int, now: datetime | None = None
) -> int:
    """Delete the photos uploaded more than `days` days ago; their recipes stay.

    Each file goes before its record, so one that can't be deleted is tried again next time.

    Returns:
        How many were deleted.
    """
    before = (now or datetime.now(UTC)) - timedelta(days=days)
    with contextlib.closing(webapp_db.connect(db_path)) as conn:
        old = webapp_db.list_old_photos(conn, before.isoformat())
        for row in old:
            (upload_dir / Path(row["photo_file"]).name).unlink(missing_ok=True)
            webapp_db.forget_photo(conn, row["id"], row["owner_id"])
    if old:
        logger.info("Deleted %s photos older than %s days", len(old), days)
    return len(old)


def _check(db_path: str | Path, upload_dir: Path, days: int) -> None:
    """Delete old photos; a failure is logged, and must not stop the site."""
    try:
        delete_old_photos(db_path, upload_dir, days)
    except Exception:
        logger.exception("Old photos could not be deleted")


@asynccontextmanager
async def running(db_path: str | Path, upload_dir: Path, days: int) -> AsyncGenerator[None]:
    """Delete old photos now, and every CHECK_SECONDS until the block ends."""

    async def keep_checking() -> None:
        while True:
            await asyncio.to_thread(_check, db_path, upload_dir, days)
            await asyncio.sleep(CHECK_SECONDS)

    task = asyncio.create_task(keep_checking())
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
