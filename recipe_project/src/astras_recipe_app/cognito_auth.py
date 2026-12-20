"""
Signing in through Amazon Cognito: OpenID Connect, authorization code flow with PKCE.

1. `start_login` makes the Cognito sign-in address to send the browser to, with a fresh
   state, nonce and PKCE code verifier. Those three go in a short-lived login cookie,
   signed with SESSION_SECRET so it can't be forged or edited. Nothing is written to the
   database before someone has signed in, so a stranger requesting /login over and over
   costs only a little CPU.
2. Cognito sends the browser back with a one-time code. `finish_login` checks the state
   against the login cookie, trades the code for tokens on the server (with the client
   secret and the code verifier), and checks the ID token: its signature against Cognito's
   published keys, the issuer, the audience, that it is an ID token, its expiry and the
   nonce. Only then is the person's identity (issuer and subject) trusted.
3. The caller looks the identity up (webapp_db.user_for_identity), checks approval, and
   starts a session (sessions.py). Cognito is not asked again on later requests.

Settings come from environment variables (ENV_NAMES): `.env` locally, the protected
settings file on the server. `settings_from_env` refuses to work with any of them missing,
so the app fails closed instead of running without real sign-in.

Error messages in LoginError are safe to show to the person; the details are logged,
never the tokens themselves.
"""

import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import jwt

logger = logging.getLogger(__name__)

ENV_NAMES = (
    "AWS_REGION",
    "COGNITO_USER_POOL_ID",
    "COGNITO_CLIENT_ID",
    "COGNITO_CLIENT_SECRET",
    "COGNITO_DOMAIN",
    "APP_BASE_URL",
    "SESSION_SECRET",
)
SCOPES = "openid email profile"
CALLBACK_PATH = "/auth/callback"
LOGIN_COOKIE_NAME = "family_recipes_login"
LOGIN_SECONDS = 10 * 60  # how long a person has to finish signing in at Cognito
CLOCK_LEEWAY_SECONDS = 60  # allowed difference between our clock and Cognito's
HTTP_TIMEOUT_SECONDS = 10
KEY_CACHE_SECONDS = 60 * 60  # how long Cognito's public keys are kept before fetching again
MIN_SECRET_LENGTH = 32
_REQUIRED_CLAIMS = ["exp", "iat", "iss", "aud", "sub", "token_use", "nonce"]
_GENERIC_FAILURE = "Signing in didn't work. Please try again."
_EXPIRED_LOGIN = "Signing in took too long or was started in another window. Please try again."


class SettingsError(Exception):
    """The sign-in settings are missing or unusable; the message names what is wrong."""


class LoginError(Exception):
    """Signing in failed. The message is safe to show to the person."""


@dataclass(frozen=True)
class CognitoSettings:
    """Where the user pool is and how this app signs in to it."""

    region: str
    user_pool_id: str
    client_id: str
    client_secret: str = field(repr=False)
    domain: str  # the Cognito domain, https://...amazoncognito.com
    app_base_url: str  # this app's own address, https://... (http://localhost when testing)
    session_secret: str = field(repr=False)

    @property
    def issuer(self) -> str:
        """The `iss` every token from this user pool carries."""
        return f"https://cognito-idp.{self.region}.amazonaws.com/{self.user_pool_id}"

    @property
    def jwks_url(self) -> str:
        """Where the user pool publishes the public keys that sign its tokens."""
        return f"{self.issuer}/.well-known/jwks.json"

    @property
    def redirect_uri(self) -> str:
        """Where Cognito sends the browser back to; must be an allowed callback URL there."""
        return self.app_base_url + CALLBACK_PATH

    @property
    def secure_cookies(self) -> bool:
        """True when the app is served over https, so cookies are marked Secure."""
        return self.app_base_url.startswith("https://")


@dataclass(frozen=True)
class LoginState:
    """What a sign-in that was started must match when Cognito sends the browser back."""

    state: str
    nonce: str
    code_verifier: str = field(repr=False)


@dataclass(frozen=True)
class Identity:
    """Who Cognito says the person is. Only `issuer` and `subject` identify them."""

    issuer: str
    subject: str
    email: str
    name: str


def is_local(url: str) -> bool:
    """True for this computer's own address, http://localhost with or without a port."""
    return url == "http://localhost" or url.startswith("http://localhost:")


def settings_from_env(env: Mapping[str, str]) -> CognitoSettings:
    """The sign-in settings from environment variables (ENV_NAMES).

    Raises:
        SettingsError: A setting is missing or blank, an address isn't https (the app's own
            address may be http://localhost for testing), the pool id isn't in the region,
            or SESSION_SECRET is shorter than MIN_SECRET_LENGTH.
    """
    missing = [name for name in ENV_NAMES if not env.get(name, "").strip()]
    if missing:
        raise SettingsError(f"Sign-in settings missing: {', '.join(missing)}")
    value = {name: env[name].strip() for name in ENV_NAMES}
    domain = value["COGNITO_DOMAIN"].rstrip("/")
    base_url = value["APP_BASE_URL"].rstrip("/")
    if not domain.startswith("https://"):
        raise SettingsError("COGNITO_DOMAIN must start with https://")
    if not (base_url.startswith("https://") or is_local(base_url)):
        raise SettingsError("APP_BASE_URL must start with https:// (or be http://localhost)")
    if not value["COGNITO_USER_POOL_ID"].startswith(value["AWS_REGION"] + "_"):
        raise SettingsError("COGNITO_USER_POOL_ID is not in AWS_REGION")
    if len(value["SESSION_SECRET"]) < MIN_SECRET_LENGTH:
        raise SettingsError(f"SESSION_SECRET must be at least {MIN_SECRET_LENGTH} characters")
    return CognitoSettings(
        region=value["AWS_REGION"],
        user_pool_id=value["COGNITO_USER_POOL_ID"],
        client_id=value["COGNITO_CLIENT_ID"],
        client_secret=value["COGNITO_CLIENT_SECRET"],
        domain=domain,
        app_base_url=base_url,
        session_secret=value["SESSION_SECRET"],
    )


# -------------------------
# Step 1: start signing in
# -------------------------


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _login_mac(settings: CognitoSettings, payload: str) -> str:
    message = b"login-state:" + payload.encode()  # a mac for this cookie and nothing else
    return hmac.new(settings.session_secret.encode(), message, hashlib.sha256).hexdigest()


def start_login(settings: CognitoSettings, now: float | None = None) -> tuple[str, str]:
    """Begin a sign-in: (the Cognito address to redirect to, the value for the login cookie).

    Set the cookie with `login_cookie_settings`.
    """
    state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)  # 86 characters; PKCE allows 43 to 128
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    query = urlencode(
        {
            "response_type": "code",
            "client_id": settings.client_id,
            "redirect_uri": settings.redirect_uri,
            "scope": SCOPES,
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    started = int(time.time() if now is None else now)
    payload = f"{state}.{nonce}.{verifier}.{started}"  # token_urlsafe never contains "."
    return (
        f"{settings.domain}/oauth2/authorize?{query}",
        f"{payload}.{_login_mac(settings, payload)}",
    )


def read_login_state(
    settings: CognitoSettings, cookie: str | None, now: float | None = None
) -> LoginState | None:
    """The sign-in this login cookie started, or None if it is missing, edited or too old."""
    if not cookie:
        return None
    payload, _, mac = cookie.rpartition(".")
    if not payload or not hmac.compare_digest(mac, _login_mac(settings, payload)):
        return None
    parts = payload.split(".")
    if len(parts) != 4 or not parts[3].isdigit():
        return None
    age = (time.time() if now is None else now) - int(parts[3])
    if not -CLOCK_LEEWAY_SECONDS <= age <= LOGIN_SECONDS:
        return None
    return LoginState(state=parts[0], nonce=parts[1], code_verifier=parts[2])


def login_cookie_settings(settings: CognitoSettings) -> dict[str, Any]:
    """Keyword arguments for setting the login cookie on a response.

    SameSite=Lax still sends it when Cognito redirects the browser back here, because that
    is a top-level navigation.
    """
    return {
        "key": LOGIN_COOKIE_NAME,
        "httponly": True,
        "samesite": "lax",
        "secure": settings.secure_cookies,
        "max_age": LOGIN_SECONDS,
        "path": "/",
    }


# -------------------------
# Step 2: finish signing in
# -------------------------

PostForm = Callable[[str, dict[str, str], dict[str, str]], dict[str, Any]]
SigningKey = Callable[[str], Any]


def _post_form(url: str, data: dict[str, str], headers: dict[str, str]) -> dict[str, Any]:
    """POST a form and return the JSON reply.

    Raises:
        LoginError: The request failed, or the reply wasn't a JSON object.
    """
    request = Request(url, data=urlencode(data).encode(), headers=headers, method="POST")
    try:
        with urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
            reply = json.loads(response.read())
    except HTTPError as error:
        try:
            reason = json.loads(error.read()).get("error", "")
        except ValueError, AttributeError:
            reason = ""
        logger.warning("Cognito refused the code exchange: HTTP %s %s", error.code, reason)
        raise LoginError(_GENERIC_FAILURE) from error
    except (URLError, TimeoutError, ValueError) as error:
        logger.warning("Couldn't reach Cognito to exchange the code: %s", type(error).__name__)
        raise LoginError(_GENERIC_FAILURE) from error
    if not isinstance(reply, dict):
        raise LoginError(_GENERIC_FAILURE)
    return reply


_key_clients: dict[str, jwt.PyJWKClient] = {}


def _cognito_signing_key(settings: CognitoSettings) -> SigningKey:
    """Find the key that signed a token among the user pool's published keys (cached).

    PyJWKClient fetches the keys again only for a key id it hasn't seen, and no more than
    once per cooldown, so a flood of bad tokens can't make it fetch over and over.
    """
    client = _key_clients.get(settings.jwks_url)
    if client is None:
        client = jwt.PyJWKClient(
            settings.jwks_url,
            cache_keys=True,
            lifespan=KEY_CACHE_SECONDS,
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        _key_clients[settings.jwks_url] = client
    return lambda token: client.get_signing_key_from_jwt(token).key


def verify_id_token(
    settings: CognitoSettings, token: str, nonce: str, signing_key: SigningKey | None = None
) -> dict[str, Any]:
    """The claims of a Cognito ID token, after checking everything that makes it trustworthy.

    Checks the RS256 signature, issuer, audience (this app's client id), that it is an ID
    token, its expiry and issue time, and that its nonce is the one this sign-in started with.

    Raises:
        LoginError: Any check failed.
    """
    key_for = signing_key or _cognito_signing_key(settings)
    try:
        claims = jwt.decode(
            token,
            key_for(token),
            algorithms=["RS256"],
            audience=settings.client_id,
            issuer=settings.issuer,
            leeway=CLOCK_LEEWAY_SECONDS,
            options={"require": _REQUIRED_CLAIMS},
        )
    except jwt.PyJWTError as error:
        logger.warning("Rejected an ID token: %s", type(error).__name__)
        raise LoginError(_GENERIC_FAILURE) from error
    if claims.get("token_use") != "id":
        logger.warning("Rejected a token that isn't an ID token")
        raise LoginError(_GENERIC_FAILURE)
    if not hmac.compare_digest(str(claims.get("nonce")), nonce):
        logger.warning("Rejected an ID token with the wrong nonce")
        raise LoginError(_GENERIC_FAILURE)
    return claims


def finish_login(
    settings: CognitoSettings,
    login: LoginState | None,
    returned_state: str | None,
    code: str | None,
    error: str | None = None,
    *,
    post_form: PostForm = _post_form,
    signing_key: SigningKey | None = None,
) -> Identity:
    """Complete a sign-in from Cognito's redirect back to CALLBACK_PATH.

    Args:
        settings: The sign-in settings.
        login: The sign-in this browser started (`read_login_state`), or None.
        returned_state, code, error: The `state`, `code` and `error` query parameters.
        post_form: Sends the code exchange; replaced in tests.
        signing_key: Finds the key that signed a token; replaced in tests.

    Returns:
        The verified identity. The caller still checks that this person is approved.

    Raises:
        LoginError: The person cancelled or Cognito reported an error, the state doesn't
            match this browser's sign-in, or the code exchange or token checks failed.
    """
    if error:
        logger.info("Cognito returned an error instead of a code: %s", error[:50])
        raise LoginError(_GENERIC_FAILURE)
    if login is None or not returned_state or not hmac.compare_digest(returned_state, login.state):
        raise LoginError(_EXPIRED_LOGIN)
    if not code:
        raise LoginError(_GENERIC_FAILURE)
    basic = base64.b64encode(f"{settings.client_id}:{settings.client_secret}".encode()).decode()
    tokens = post_form(
        f"{settings.domain}/oauth2/token",
        {
            "grant_type": "authorization_code",
            "client_id": settings.client_id,
            "code": code,
            "redirect_uri": settings.redirect_uri,
            "code_verifier": login.code_verifier,
        },
        {
            "Authorization": f"Basic {basic}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    id_token = tokens.get("id_token")
    if not isinstance(id_token, str):
        logger.warning("Cognito's reply had no ID token")
        raise LoginError(_GENERIC_FAILURE)
    claims = verify_id_token(settings, id_token, login.nonce, signing_key)
    return Identity(
        issuer=claims["iss"],
        subject=claims["sub"],
        email=str(claims.get("email") or ""),
        name=str(claims.get("name") or ""),
    )


def logout_url(settings: CognitoSettings) -> str:
    """The Cognito address that ends the person's Cognito sign-in and returns them here.

    The return address (`APP_BASE_URL/`) must be an allowed sign-out URL in Cognito.
    """
    query = urlencode({"client_id": settings.client_id, "logout_uri": settings.app_base_url + "/"})
    return f"{settings.domain}/logout?{query}"
