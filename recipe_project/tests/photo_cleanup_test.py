"""Tests for deleting uploaded photos once they are too old (photo_cleanup.py)."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from astras_recipe_app import photo_cleanup, webapp_db
from astras_recipe_app.config_utils import ConfigError
from astras_recipe_app.photo_cleanup import delete_old_photos, photo_days


def recipe(recipe_id):
    return {"id": recipe_id, "title": "Soup", "meal_type": "Other", "content_hash": recipe_id}


@pytest.fixture
def site(tmp_path):
    """A database with two recipes read from photos, and their files."""
    db_path, uploads = tmp_path / "webapp.db", tmp_path / "uploads"
    uploads.mkdir()
    conn = webapp_db.init_db(db_path)
    owner = webapp_db.get_or_create_user(conn, "User 1")
    for name in ("old", "new"):
        webapp_db.create_recipe(conn, recipe(name), owner, f"{name}.jpg")
        (uploads / f"{name}.jpg").write_bytes(b"photo")
    added = (datetime.now(UTC) - timedelta(days=46)).isoformat()
    conn.execute("UPDATE recipes SET photo_added_at = ? WHERE id = 'old'", (added,))
    conn.commit()
    yield conn, db_path, uploads, owner
    conn.close()


def test_only_photos_past_the_limit_are_deleted_and_every_recipe_stays(site):
    conn, db_path, uploads, owner = site

    assert delete_old_photos(db_path, uploads, 45) == 1

    assert [path.name for path in uploads.iterdir()] == ["new.jpg"]
    assert webapp_db.get_photo_file(conn, "old", owner) is None
    assert webapp_db.get_photo_file(conn, "new", owner) == "new.jpg"
    assert webapp_db.count_recipes(conn) == 2
    assert delete_old_photos(db_path, uploads, 45) == 0


def test_a_longer_limit_keeps_the_photo(site):
    _, db_path, uploads, _ = site

    assert delete_old_photos(db_path, uploads, 60) == 0


def test_a_file_that_is_already_gone_does_not_stop_the_rest(site):
    _, db_path, uploads, _ = site
    (uploads / "old.jpg").unlink()

    later = datetime.now(UTC) + timedelta(days=46)

    assert delete_old_photos(db_path, uploads, 45, now=later) == 2
    assert list(uploads.iterdir()) == []


def test_photos_from_before_the_limit_get_the_full_time(site):
    conn, db_path, uploads, owner = site
    conn.execute("ALTER TABLE recipes DROP COLUMN photo_added_at")
    conn.commit()

    webapp_db.init_db(db_path).close()

    assert delete_old_photos(db_path, uploads, 45) == 0
    later = datetime.now(UTC) + timedelta(days=46)
    assert delete_old_photos(db_path, uploads, 45, now=later) == 2


def test_it_checks_again_while_the_site_runs_and_survives_a_failure(site, monkeypatch, caplog):
    _, db_path, uploads, _ = site
    calls = []

    def flaky(*args):
        calls.append(args)
        if len(calls) == 1:
            raise OSError("disk trouble")

    monkeypatch.setattr(photo_cleanup, "CHECK_SECONDS", 0.01)
    monkeypatch.setattr(photo_cleanup, "delete_old_photos", flaky)

    async def scenario():
        async with photo_cleanup.running(db_path, uploads, 45):
            for _ in range(500):
                if len(calls) >= 3:
                    break
                await asyncio.sleep(0.01)

    asyncio.run(scenario())

    assert len(calls) >= 3
    assert "Old photos could not be deleted" in caplog.text


def test_the_limit_comes_from_the_config():
    assert photo_days({"photo_days": 10}) == 10
    assert photo_days({}) == photo_cleanup.DEFAULT_PHOTO_DAYS


@pytest.mark.parametrize("bad", [0, -1, "45", 1.5, True, None])
def test_a_limit_that_is_not_a_number_of_days_is_refused(bad):
    with pytest.raises(ConfigError, match="photo_days"):
        photo_days({"photo_days": bad})
