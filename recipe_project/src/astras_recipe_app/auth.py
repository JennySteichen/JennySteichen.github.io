"""
Who is making a request: the signed cookie that remembers a person.

`auth.mode` in config.yaml says how people sign in, and the app doesn't start without it
(`sign_in_mode`):

- `cognito`: through Amazon Cognito (signin_routes.py). This is the one for the server.
- `dev`: the STAND-IN sign-in, which the rest of this module is for. The login page lists
  the users and anyone may pick one, with no password. That is for running the app on your
  own computer only, bound to 127.0.0.1, so the app refuses to start with it when the
  settings are a server's.

The rest of the app asks for "the current user" and doesn't care how they were identified.

The stand-in's cookie holds the user's id and an HMAC of it under a secret made when the app
starts, so it can't be forged or edited, and every restart signs everyone out.
"""

import hashlib
import hmac
import secrets
from collections.abc import Mapping
from typing import Any

from astras_recipe_app import cognito_auth
from astras_recipe_app.config_utils import ConfigError

COOKIE_NAME = "recipe_session"
DEV_MODE = "dev"
COGNITO_MODE = "cognito"
TRUSTED_IP_HEADER_ENV = "TRUSTED_CLIENT_IP_HEADER"


class NotSignedIn(Exception):
    """The request has no valid sign-in; the app sends the person to the login page."""


def sign_in_mode(app_config: Mapping[str, Any], environment: Mapping[str, str]) -> str:
    """How people sign in: COGNITO_MODE or DEV_MODE.

    Raises:
        ConfigError: `auth.mode` is missing or something else, or it is `dev` while the
            environment is a server's: APP_BASE_URL isn't http://localhost, or
            TRUSTED_CLIENT_IP_HEADER is set.
    """
    mode = (app_config.get("auth") or {}).get("mode")
    if mode not in (DEV_MODE, COGNITO_MODE):
        raise ConfigError(f"auth.mode must be '{COGNITO_MODE}' or '{DEV_MODE}'")
    if mode == DEV_MODE:
        base_url = environment.get("APP_BASE_URL", "").strip().rstrip("/")
        proxied = environment.get(TRUSTED_IP_HEADER_ENV, "").strip()
        if proxied or (base_url and not cognito_auth.is_local(base_url)):
            raise ConfigError(
                "auth.mode is 'dev', which has no passwords, but APP_BASE_URL or "
                f"{TRUSTED_IP_HEADER_ENV} is set for a server. Use '{COGNITO_MODE}' there"
            )
    return mode


def new_secret() -> bytes:
    """A fresh random key for signing cookies."""
    return secrets.token_bytes(32)


def _mac(user_id: int, secret: bytes) -> str:
    return hmac.new(secret, str(user_id).encode(), hashlib.sha256).hexdigest()


def make_session(user_id: int, secret: bytes) -> str:
    """The cookie value for a signed-in user."""
    return f"{user_id}.{_mac(user_id, secret)}"


def read_session(cookie: str | None, secret: bytes) -> int | None:
    """The user id in a cookie value, or None when it is missing, damaged or not ours."""
    if not cookie:
        return None
    user_part, _, mac = cookie.partition(".")
    if not user_part.isdigit():
        return None
    user_id = int(user_part)
    return user_id if hmac.compare_digest(mac, _mac(user_id, secret)) else None
