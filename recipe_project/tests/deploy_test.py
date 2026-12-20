"""Checks of the server files in deploy/ that keep the recipe app safe to run.

The app and Nginx must listen only on the server itself, and uvicorn must not trust forwarded
headers: the app decides which client address to count (rate_limits.client_address).
"""

import re
from pathlib import Path

import yaml

from astras_recipe_app import backup, photo_queue, recipe_photo
from astras_recipe_app.auth import COGNITO_MODE
from astras_recipe_app.cognito_auth import ENV_NAMES
from astras_recipe_app.webapp import TEMPLATE_DIR

DEPLOY_DIR = Path(__file__).resolve().parents[1] / "deploy"


def read(name: str) -> str:
    return (DEPLOY_DIR / name).read_text(encoding="utf-8")


def exec_start() -> str:
    """The service's ExecStart command, with its continued lines joined."""
    joined = read("family-recipes.service").replace("\\\n", " ")
    match = re.search(r"^ExecStart=(.*)$", joined, re.MULTILINE)
    assert match
    return " ".join(match.group(1).split())


def test_the_app_listens_only_on_this_machine():
    assert "--host 127.0.0.1 --port 8000" in exec_start()


def test_uvicorn_ignores_forwarded_client_addresses():
    assert "--no-proxy-headers" in exec_start()


def test_one_worker_so_the_request_limits_are_counted_in_one_place():
    assert "--workers 1" in exec_start()


def test_the_service_cannot_write_outside_its_state_folder():
    service = read("family-recipes.service")

    assert "ProtectSystem=strict" in service
    assert "NoNewPrivileges=true" in service
    assert "StateDirectory=family-recipes" in service


def test_nginx_listens_only_on_this_machine_and_passes_to_the_app():
    conf = read("nginx-family-recipes.conf")

    assert re.findall(r"^\s*listen\s+([^;]+);", conf, re.MULTILINE) == ["127.0.0.1:8080"]
    assert "proxy_pass http://127.0.0.1:8000;" in conf


def test_nginx_drops_forwarding_headers_a_client_could_set():
    conf = read("nginx-family-recipes.conf")

    for header in ("X-Forwarded-For", "X-Real-IP", "Forwarded"):
        assert f'proxy_set_header {header} "";' in conf


def test_nginx_limits_requests_and_body_size():
    conf = read("nginx-family-recipes.conf")

    assert "limit_req zone=" in conf
    assert "limit_conn " in conf
    assert "client_max_body_size 256k;" in conf


def test_the_settings_template_names_every_setting_and_holds_no_secrets():
    settings = dict(
        line.split("=", 1)
        for line in read("app.env.example").splitlines()
        if line and not line.startswith("#")
    )

    assert set(ENV_NAMES) <= set(settings)
    assert settings["COGNITO_CLIENT_SECRET"] == ""
    assert settings["SESSION_SECRET"] == ""
    assert settings["TRUSTED_CLIENT_IP_HEADER"] == "CF-Connecting-IP"


def test_the_database_is_in_the_service_state_folder():
    config = yaml.safe_load(read("config.server.yaml"))

    assert config["paths"]["webapp_db"].startswith("/var/lib/family-recipes/")


def test_the_server_runs_the_recipe_app_with_the_real_sign_in():
    config = yaml.safe_load(read("config.server.yaml"))

    assert "uvicorn astras_recipe_app.webapp:app " in exec_start()
    assert config["auth"]["mode"] == COGNITO_MODE


def test_nginx_lets_a_photo_through_and_waits_for_it_to_be_read():
    assert yaml.safe_load(read("config.server.yaml"))["photo_upload"] is True
    upload = (
        read("nginx-family-recipes.conf").partition("location = /upload {")[2].partition("}")[0]
    )

    largest = int(upload.partition("client_max_body_size ")[2].partition("m;")[0])
    longest = int(upload.partition("proxy_read_timeout ")[2].partition("s;")[0])

    assert largest * 1024 * 1024 > recipe_photo.MAX_PHOTO_BYTES
    assert longest > photo_queue.MAX_WAIT_SECONDS + recipe_photo.HELPER_SECONDS
    assert "proxy_set_header" not in upload  # one here would drop all the shared ones


def test_waiting_and_reading_end_before_cloudflare_gives_up():
    assert photo_queue.MAX_WAIT_SECONDS + recipe_photo.HELPER_SECONDS < 100


def test_running_out_of_memory_stops_the_photo_helper_and_not_the_site():
    assert "OOMPolicy=continue" in read("family-recipes.service")


def test_no_page_has_a_script_the_content_policy_would_block():
    conf = read("nginx-family-recipes.conf")
    assert "script-src" not in conf  # so default-src 'self' decides: files only, none inline

    for path in TEMPLATE_DIR.glob("*.html"):
        page = path.read_text(encoding="utf-8")
        assert not re.search(r"<[^>]*\son[a-z]+\s*=", page), path.name
        assert not re.search(r"<script(?![^>]*\ssrc=\"/static/)", page), path.name


def test_every_server_command_works_on_the_recipe_apps_database():
    for name in ("family-recipes-users", "family-recipes-backups", "family-recipes-backup.service"):
        assert "--prototype" not in read(name), name


def test_the_app_does_not_get_the_backup_key():
    assert "backup.env" not in read("family-recipes.service")
    assert "EnvironmentFile=/etc/family-recipes/backup.env" in read("family-recipes-backup.service")


def test_the_backup_settings_template_holds_no_secrets():
    settings = dict(
        line.split("=", 1)
        for line in read("backup.env.example").splitlines()
        if line and not line.startswith("#")
    )

    assert settings == {
        "AWS_REGION": "us-east-1",
        "BACKUP_BUCKET": "",
        "ALERT_TOPIC_ARN": "",
        "AWS_ACCESS_KEY_ID": "",
        "AWS_SECRET_ACCESS_KEY": "",
    }


def test_the_backup_bucket_is_private_and_survives_the_stack():
    bucket = yaml.safe_load(read("backup-bucket.yaml"))["Resources"]["BackupBucket"]

    assert set(bucket["Properties"]["PublicAccessBlockConfiguration"].values()) == {True}
    assert bucket["DeletionPolicy"] == "Retain"


def test_the_servers_key_can_only_add_and_list_backups_and_send_alerts():
    user = yaml.safe_load(read("backup-bucket.yaml"))["Resources"]["ServerUser"]
    statements = user["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]

    assert [statement["Action"] for statement in statements] == [
        "s3:PutObject",
        "s3:ListBucket",
        "cloudwatch:PutMetricData",
        "sns:Publish",
    ]


def test_photos_in_use_are_sent_again_before_the_bucket_deletes_them():
    resources = yaml.safe_load(read("backup-bucket.yaml"))["Resources"]
    rules = resources["BackupBucket"]["Properties"]["LifecycleConfiguration"]["Rules"]
    days = {rule["Prefix"]: rule["ExpirationInDays"] for rule in rules if "Prefix" in rule}

    assert days[backup.DB_PREFIX] == 30
    assert days[backup.PHOTO_PREFIX] >= days[backup.DB_PREFIX] + backup.PHOTO_REFRESH_DAYS


def test_the_missing_backup_alarm_watches_what_the_backup_reports():
    alarm = yaml.safe_load(read("backup-bucket.yaml"))["Resources"]["BackupMissingAlarm"]

    assert alarm["Properties"]["Namespace"] == backup.METRIC_NAMESPACE
    assert alarm["Properties"]["MetricName"] == backup.METRIC_NAME
    assert alarm["Properties"]["TreatMissingData"] == "breaching"


def test_the_approval_command_runs_as_the_service_user():
    wrapper = read("family-recipes-users")

    assert wrapper.startswith("#!/bin/sh\n")
    assert "sudo -u family-recipes" in wrapper
    assert "astras_recipe_app.manage_users" in wrapper
