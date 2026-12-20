"""Tests for the S3 backup and restore (backup.py). A dictionary stands in for the bucket, so
nothing goes over the network."""

import gzip
import io
import logging
from datetime import UTC, datetime, timedelta

import pytest
from botocore.exceptions import ClientError

from astras_recipe_app import backup, webapp_db

NOW = datetime(2026, 12, 20, 8, 20, tzinfo=UTC)
TODAYS_KEY = "db/2026-12-20T082000Z.db.gz"


class FakeS3:
    """A bucket in memory. `now` is the time new files get."""

    def __init__(self):
        self.files = {}
        self.sent = []
        self.now = NOW

    def put_object(self, Bucket, Key, Body):
        assert Bucket == "backups"
        self.files[Key] = (Body.read(), self.now)
        self.sent.append(Key)

    def get_object(self, Bucket, Key):
        assert Bucket == "backups"
        return {"Body": io.BytesIO(self.files[Key][0])}

    def get_paginator(self, name):
        assert name == "list_objects_v2"
        return self

    def paginate(self, Bucket, Prefix):
        assert Bucket == "backups"
        found = [
            {"Key": key, "LastModified": when}
            for key, (_, when) in sorted(self.files.items())
            if key.startswith(Prefix)
        ]
        yield from ({"Contents": [item]} for item in found)  # one per page, to test paging
        yield {}


class FakeCloudWatch:
    def __init__(self):
        self.reports = []

    def put_metric_data(self, Namespace, MetricData):
        self.reports.append((Namespace, MetricData[0]["MetricName"], MetricData[0]["Value"]))


@pytest.fixture
def s3():
    return FakeS3()


@pytest.fixture
def cloudwatch():
    return FakeCloudWatch()


def add_recipe(db_path, recipe_id, photo=None):
    conn = webapp_db.init_db(db_path)
    owner = webapp_db.get_or_create_user(conn, "User 1")
    recipe = {
        "id": recipe_id,
        "title": recipe_id.title(),
        "meal_type": "Soup",
        "content_hash": recipe_id,
        "source": {"file_path": "fixture.txt", "file_type": "txt"},
        "ingredients": [],
        "instructions": [],
    }
    webapp_db.create_recipe(conn, recipe, owner, photo)
    conn.close()
    if photo:
        uploads = db_path.parent / "uploads"
        uploads.mkdir(exist_ok=True)
        (uploads / photo).write_bytes(f"picture of {recipe_id}".encode())


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "live" / "webapp.db"
    add_recipe(path, "soup", "soup.jpg")
    add_recipe(path, "stew")
    return path


# -------------------------
# Backing up
# -------------------------


def test_a_backup_sends_the_photos_then_the_database_then_reports(db_path, s3, cloudwatch):
    key = backup.run_backup(db_path, s3, cloudwatch, "backups", NOW)

    assert key == TODAYS_KEY
    assert s3.sent == ["photos/soup.jpg", TODAYS_KEY]
    assert gzip.decompress(s3.files[TODAYS_KEY][0]).startswith(b"SQLite format 3")
    assert cloudwatch.reports == [("FamilyRecipes", "BackupSucceeded", 1)]


def test_a_backup_includes_changes_the_app_has_just_made(db_path, s3, cloudwatch, tmp_path):
    app = webapp_db.connect(db_path)  # the running app: its changes are still in the log file
    app.execute("UPDATE recipes SET title = 'Just edited' WHERE id = 'stew'")
    app.commit()
    try:
        backup.run_backup(db_path, s3, cloudwatch, "backups", NOW)
    finally:
        app.close()

    backup.restore(s3, "backups", tmp_path / "restored", "webapp.db")
    conn = webapp_db.connect(tmp_path / "restored" / "webapp.db")
    titles = {recipe["title"] for recipe in webapp_db.list_recipes(conn)}
    conn.close()
    assert "Just edited" in titles


def test_photos_are_sent_once_and_again_only_before_they_would_expire(db_path, s3, cloudwatch):
    sent_on = []
    for day in range(32):
        s3.now, s3.sent = NOW + timedelta(days=day), []
        backup.run_backup(db_path, s3, cloudwatch, "backups", s3.now)
        if "photos/soup.jpg" in s3.sent:
            sent_on.append(day)

    assert sent_on == [0, 15, 30]


def test_a_missing_photo_is_logged_and_does_not_stop_the_backup(db_path, s3, cloudwatch, caplog):
    (db_path.parent / "uploads" / "soup.jpg").unlink()

    with caplog.at_level(logging.WARNING):
        backup.run_backup(db_path, s3, cloudwatch, "backups", NOW)

    assert s3.sent == [TODAYS_KEY]
    assert "soup.jpg is missing" in caplog.text


def test_a_missing_database_is_an_error_not_an_empty_backup(tmp_path, s3, cloudwatch):
    with pytest.raises(FileNotFoundError, match="no database"):
        backup.run_backup(tmp_path / "gone.db", s3, cloudwatch, "backups", NOW)

    assert not (tmp_path / "gone.db").exists()
    assert (s3.sent, cloudwatch.reports) == ([], [])


def test_a_failed_upload_is_not_reported_as_a_success(db_path, s3, cloudwatch):
    def refuse(**_kwargs):
        raise ClientError({"Error": {"Code": "AccessDenied"}}, "PutObject")

    s3.put_object = refuse
    with pytest.raises(ClientError):
        backup.run_backup(db_path, s3, cloudwatch, "backups", NOW)

    assert cloudwatch.reports == []


# -------------------------
# Restoring
# -------------------------


def test_restoring_gives_back_the_recipes_and_photos(db_path, s3, cloudwatch, tmp_path):
    backup.run_backup(db_path, s3, cloudwatch, "backups", NOW)

    summary = backup.restore(s3, "backups", tmp_path / "restored", "webapp.db")

    assert "2 recipes, 1 users, 1 of 1 photos" in summary
    photo = tmp_path / "restored" / "uploads" / "soup.jpg"
    assert photo.read_bytes() == b"picture of soup"
    assert sorted(path.name for path in (tmp_path / "restored").iterdir()) == [
        "uploads",
        "webapp.db",
    ]


def test_an_older_backup_can_be_chosen_and_the_newest_is_the_default(
    db_path, s3, cloudwatch, tmp_path
):
    backup.run_backup(db_path, s3, cloudwatch, "backups", NOW)
    add_recipe(db_path, "curry")
    newest = backup.run_backup(db_path, s3, cloudwatch, "backups", NOW + timedelta(days=1))

    assert backup.list_backups(s3, "backups") == [newest, TODAYS_KEY]
    assert "3 recipes" in backup.restore(s3, "backups", tmp_path / "a", "webapp.db")
    assert "2 recipes" in backup.restore(s3, "backups", tmp_path / "b", "webapp.db", TODAYS_KEY)


def test_a_photo_missing_from_the_backup_is_named(db_path, s3, cloudwatch, tmp_path):
    backup.run_backup(db_path, s3, cloudwatch, "backups", NOW)
    del s3.files["photos/soup.jpg"]

    summary = backup.restore(s3, "backups", tmp_path / "restored", "webapp.db")

    assert "0 of 1 photos" in summary
    assert "Photos not in the backup: soup.jpg" in summary


def test_restoring_never_writes_over_anything(db_path, s3, cloudwatch):
    backup.run_backup(db_path, s3, cloudwatch, "backups", NOW)
    before = db_path.read_bytes()

    with pytest.raises(backup.BackupError, match="is not empty"):
        backup.restore(s3, "backups", db_path.parent, "webapp.db")

    assert db_path.read_bytes() == before


def test_restoring_a_backup_that_is_not_there_is_an_error(db_path, s3, cloudwatch, tmp_path):
    with pytest.raises(backup.BackupError, match="no backups"):
        backup.restore(s3, "backups", tmp_path / "restored", "webapp.db")
    backup.run_backup(db_path, s3, cloudwatch, "backups", NOW)
    with pytest.raises(backup.BackupError, match="no backup called"):
        backup.restore(s3, "backups", tmp_path / "restored", "webapp.db", "db/other.db.gz")


@pytest.mark.parametrize("cut", [0, 5, 40])
def test_a_damaged_download_is_an_error(db_path, s3, cloudwatch, tmp_path, cut):
    backup.run_backup(db_path, s3, cloudwatch, "backups", NOW)
    body, when = s3.files[TODAYS_KEY]
    s3.files[TODAYS_KEY] = (body[cut:-40] if cut else body[:-40], when)

    with pytest.raises(backup.BackupError, match="damaged"):
        backup.restore(s3, "backups", tmp_path / "restored", "webapp.db")


def test_a_backup_that_is_not_a_database_is_an_error(s3, tmp_path):
    s3.files[TODAYS_KEY] = (gzip.compress(b"not a database" * 100), NOW)

    with pytest.raises(webapp_db.DamagedDatabaseError):
        backup.restore(s3, "backups", tmp_path / "restored", "webapp.db")


# -------------------------
# The command
# -------------------------


@pytest.fixture
def command(db_path, s3, cloudwatch, monkeypatch):
    """`main` with the fake clients; returns what each client was made with."""
    made = []

    def client(name, **options):
        made.append((name, options))
        return {"s3": s3, "cloudwatch": cloudwatch}[name]

    config = {"paths": {"webapp_db": str(db_path), "signin_db": str(db_path)}}
    monkeypatch.setattr(backup, "load_config", lambda _path: config)
    monkeypatch.setattr(backup, "configure_logging_from_config", lambda _config: None)
    monkeypatch.setattr(backup.boto3, "client", client)
    monkeypatch.setattr("builtins.input", lambda _prompt: " restore-id ")
    monkeypatch.setattr(backup.getpass, "getpass", lambda _prompt: "restore-secret")
    monkeypatch.setenv("BACKUP_BUCKET", "backups")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    return made


def test_the_nightly_run_uses_the_servers_own_key(command, s3):
    assert backup.main(["--prototype", "run"]) == 0

    assert [name for name, _ in command] == ["s3", "cloudwatch"]
    assert all("aws_access_key_id" not in options for _, options in command)
    assert len(s3.sent) == 2


def test_listing_and_restoring_ask_for_the_restore_key(command, capsys, tmp_path):
    assert backup.main(["run"]) == 0
    command.clear()

    assert backup.main(["list"]) == 0
    assert "db/" in capsys.readouterr().out
    assert backup.main(["restore", "--to", str(tmp_path / "restored")]) == 0
    assert "2 recipes" in capsys.readouterr().out
    assert (tmp_path / "restored" / "webapp.db").is_file()
    for _, options in command:
        assert options["aws_access_key_id"] == "restore-id"
        assert options["aws_secret_access_key"] == "restore-secret"


def test_a_problem_is_one_line_and_a_failing_exit_code(command, monkeypatch, capsys):
    monkeypatch.delenv("BACKUP_BUCKET")

    assert backup.main(["run"]) == 1

    assert "Name the bucket" in capsys.readouterr().err
