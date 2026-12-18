"""Checks of the server files in deploy/ that keep the prototype safe to run.

The app and Nginx must listen only on the server itself, and uvicorn must not trust forwarded
headers: the app decides which client address to count (rate_limits.client_address).
"""

import re
from pathlib import Path

import yaml

from astras_recipe_app.cognito_auth import ENV_NAMES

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
    assert "client_max_body_size 64k;" in conf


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

    assert config["paths"]["signin_db"].startswith("/var/lib/family-recipes/")


def test_the_approval_command_runs_as_the_service_user_on_the_prototype():
    wrapper = read("family-recipes-users")

    assert wrapper.startswith("#!/bin/sh\n")
    assert "sudo -u family-recipes" in wrapper
    assert "manage_users --prototype" in wrapper
