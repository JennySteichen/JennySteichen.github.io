"""
Signing in through Cognito, as pages and checks an app can add: the recipe app (webapp.py)
and the sign-in prototype (signin_prototype.py) both use these.

- `start` reads and checks the settings when the app starts. If one is missing or unsafe the
  app doesn't start (fails closed).
- `cognito_router` has the sign-in pages:

      GET  /login          start signing in at Cognito
      GET  /auth/callback  Cognito sends the browser back here
      POST /logout         sign out here and at Cognito

- `public_router` has the pages anyone may open: /health and /privacy.
- `add_guard` puts the request limits (rate_limits.py) and the check for forged posts
  (csrf.py) in front of every page. Sign-in attempts are limited before anything reaches
  Cognito, and a client with too many refused requests is turned away early unless it has a
  session cookie. Behind Nginx and the Cloudflare Tunnel, set
  TRUSTED_CLIENT_IP_HEADER=CF-Connecting-IP so each visitor is counted by their own address.

A first sign-in creates an unapproved user and no session; only an admin command
(manage_users.py) approves them.
"""

import logging
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Annotated, Any, Protocol

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from fastapi.templating import Jinja2Templates

from astras_recipe_app import auth, cognito_auth, csrf, rate_limits, sessions, webapp_db
from astras_recipe_app.config_utils import ConfigError

logger = logging.getLogger(__name__)

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
PRIVACY_TEMPLATE = "privacy_template.html"
templates = Jinja2Templates(directory=str(TEMPLATE_DIR))

LOGIN_PATHS = frozenset({"/login", cognito_auth.CALLBACK_PATH})
ALWAYS_OPEN = frozenset({"/health"})  # cheap, says nothing, and the server's checks use it
DENIED_CATEGORIES = {401: "invalid_session", 403: "forbidden"}


class ShowPage(Protocol):
    """How an app shows a short sign-in message in its own style."""

    def __call__(
        self,
        request: Request,
        heading: str,
        *,
        message: str = "",
        show_sign_in: bool = False,
        status_code: int = 200,
    ) -> Response:
        """A page with this heading and message, and a sign-in link when asked for."""
        ...


def get_db(request: Request):
    """Per-request SQLite connection. Each request gets its own, never shared
    between requests; FastAPI may open it, use it in the route and close it on
    different threads of its threadpool, which `any_thread` allows."""
    conn = webapp_db.connect(request.app.state.db_path, any_thread=True)
    try:
        yield conn
    finally:
        conn.close()


# FastAPI's recommended form for dependencies (avoids a function call in a default argument).
DbConn = Annotated[webapp_db.Connection, Depends(get_db)]


def session_user(request: Request, conn: DbConn) -> webapp_db.Row | None:
    """The approved user this request's session belongs to, or None."""
    return sessions.current_user(conn, request.cookies.get(sessions.COOKIE_NAME))


SessionUser = Annotated[webapp_db.Row | None, Depends(session_user)]


# -------------------------
# Starting the app
# -------------------------


def start(
    application: FastAPI,
    app_config: Mapping[str, Any],
    environment: Mapping[str, str],
    clock: Callable[[], float] | None = None,
) -> None:
    """Turn on Cognito sign-in and the request limits for an app that is starting.

    Raises:
        cognito_auth.SettingsError: A Cognito setting is missing or unsafe.
        ConfigError: The `rate_limits` section is wrong.
    """
    settings = cognito_auth.settings_from_env(environment)
    try:
        limits = rate_limits.limits_from_config(app_config.get("rate_limits"))
    except ValueError as error:
        raise ConfigError(str(error)) from error
    application.state.limiter = rate_limits.RateLimiter(limits, clock or time.monotonic)
    application.state.trusted_ip_header = environment.get(auth.TRUSTED_IP_HEADER_ENV) or None
    application.state.settings = settings


# -------------------------
# The checks in front of every page
# -------------------------


def too_many_requests(decision: rate_limits.Decision) -> PlainTextResponse:
    """The minimal reply for a request over a limit: no page, no database work."""
    return PlainTextResponse(
        "Too many requests. Please wait a minute and try again.",
        status_code=429,
        headers={"Retry-After": str(decision.retry_after)},
    )


def add_guard(application: FastAPI) -> None:
    """Put the request limits and the forged-post check in front of every page.

    Until `start` has turned on Cognito sign-in (the recipe app in dev mode never does),
    requests pass straight through.
    """

    @application.middleware("http")
    async def guard(request: Request, call_next: Callable[..., Any]) -> Response:
        """Request limits first, then refuse forged posts, then count what was refused."""
        state = request.app.state
        settings: cognito_auth.CognitoSettings | None = getattr(state, "settings", None)
        if settings is None:
            return await call_next(request)
        limiter: rate_limits.RateLimiter = state.limiter
        client = rate_limits.client_address(
            request.client.host if request.client else "", request.headers, state.trusted_ip_header
        )
        path = request.url.path
        decision = rate_limits.Decision(allowed=True)
        if path in LOGIN_PATHS:
            decision = limiter.attempt("login", client)
        elif path not in ALWAYS_OPEN and sessions.COOKIE_NAME not in request.cookies:
            for category in DENIED_CATEGORIES.values():
                decision = limiter.check(category, client)
                if not decision.allowed:
                    break
        if not decision.allowed:
            if decision.first_refusal:
                logger.warning("Request limit reached for %s at %s", client, path)
            return too_many_requests(decision)
        if not csrf.is_same_origin(request.method, request.headers, settings.app_base_url):
            limiter.record("forbidden", client)
            logger.info("Refused a %s to %s from another site", request.method, path)
            return JSONResponse({"detail": "Forbidden"}, status_code=403)
        response = await call_next(request)
        category = DENIED_CATEGORIES.get(response.status_code)
        if category:
            limiter.record(category, client)
        return response


# -------------------------
# Pages anyone may open
# -------------------------

public_router = APIRouter()


@public_router.get("/health")
def health() -> dict[str, str]:
    """Public: the app is running. Says nothing else."""
    return {"status": "ok"}


@public_router.get("/privacy", response_class=HTMLResponse)
def privacy(request: Request) -> HTMLResponse:
    """Public: the privacy policy (Google sign-in links to it)."""
    return templates.TemplateResponse(request, PRIVACY_TEMPLATE)


# -------------------------
# Signing in and out
# -------------------------


def cognito_router(
    show_page: ShowPage,
    landing: str,
    *,
    post_form: cognito_auth.PostForm | None = None,
    signing_key: cognito_auth.SigningKey | None = None,
) -> APIRouter:
    """The sign-in, callback and sign-out pages.

    Args:
        show_page: Shows "Waiting for approval" and failed sign-ins in the app's own style.
        landing: The path a person goes to once signed in.
        post_form, signing_key: Replace the calls to Cognito; for tests only.
    """
    router = APIRouter()
    cognito_options: dict[str, Callable[..., Any]] = {}
    if post_form is not None:
        cognito_options["post_form"] = post_form
    if signing_key is not None:
        cognito_options["signing_key"] = signing_key

    @router.get("/login")
    def login(request: Request, user: SessionUser) -> Response:
        """Send the browser to Cognito to sign in (or straight on, if already signed in)."""
        if user is not None:
            return RedirectResponse(landing, status_code=303)
        settings: cognito_auth.CognitoSettings = request.app.state.settings
        url, cookie = cognito_auth.start_login(settings)
        response = RedirectResponse(url, status_code=303)
        response.set_cookie(value=cookie, **cognito_auth.login_cookie_settings(settings))
        return response

    @router.get(cognito_auth.CALLBACK_PATH)
    def callback(request: Request, conn: DbConn) -> Response:
        """Finish signing in: check everything, then start a session for an approved user."""
        settings: cognito_auth.CognitoSettings = request.app.state.settings
        query = request.query_params
        login_state = cognito_auth.read_login_state(
            settings, request.cookies.get(cognito_auth.LOGIN_COOKIE_NAME)
        )
        try:
            identity = cognito_auth.finish_login(
                settings,
                login_state,
                query.get("state"),
                query.get("code"),
                query.get("error"),
                **cognito_options,
            )
        except cognito_auth.LoginError as error:
            response = show_page(
                request, "Signing in failed", message=str(error), show_sign_in=True, status_code=400
            )
            response.delete_cookie(cognito_auth.LOGIN_COOKIE_NAME, path="/")
            return response
        user = webapp_db.user_for_identity(
            conn, identity.issuer, identity.subject, identity.email, identity.name
        )
        if not user["is_approved"]:
            logger.info("User %s signed in but is not approved yet", user["id"])
            response = show_page(
                request,
                "Waiting for approval",
                message="You signed in, but an admin still needs to approve you. "
                "Try again after they have.",
                status_code=403,
            )
        else:
            token = sessions.start_session(conn, user["id"])
            response = RedirectResponse(landing, status_code=303)
            response.set_cookie(value=token, **sessions.cookie_settings(settings.secure_cookies))
            logger.info("User %s signed in", user["id"])
        response.delete_cookie(cognito_auth.LOGIN_COOKIE_NAME, path="/")
        return response

    @router.post("/logout")
    def logout(request: Request, conn: DbConn) -> Response:
        """Sign out: end this session, then end the Cognito sign-in too."""
        settings: cognito_auth.CognitoSettings = request.app.state.settings
        sessions.end_session(conn, request.cookies.get(sessions.COOKIE_NAME))
        response = RedirectResponse(cognito_auth.logout_url(settings), status_code=303)
        response.delete_cookie(sessions.COOKIE_NAME, path="/")
        return response

    return router
