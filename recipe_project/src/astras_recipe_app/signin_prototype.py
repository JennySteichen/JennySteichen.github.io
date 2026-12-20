"""
The sign-in prototype: two test users sign in through Amazon Cognito and see a greeting.

It proves the real sign-in end to end (cognito_auth.py, sessions.py, the users table)
before the recipe app uses it. It holds no recipes, accepts no uploads and has its own
database file (`paths.signin_db` in config.yaml), so no real data is involved.

Pages:

    GET  /               public: a sign-in link, or who you are and a sign-out button
    GET  /health         public: {"status": "ok"}, nothing else
    GET  /privacy        public: the privacy policy (Google sign-in links to it)
    GET  /login          start signing in at Cognito
    GET  /auth/callback  Cognito sends the browser back here
    GET  /me             your identity as JSON (signed in and approved only)
    GET  /protected      your greeting (signed in and approved only)
    POST /logout         sign out here and at Cognito

The API docs pages (/docs, /redoc, /openapi.json) are switched off. There is no stand-in
sign-in. If any Cognito setting is missing the app refuses to start (fails closed).

Every request first passes the request limits (rate_limits.py): sign-in attempts are limited
before anything reaches Cognito, and a client with too many refused requests is turned away
early unless it has a session cookie. Behind Nginx and the Cloudflare Tunnel, set
TRUSTED_CLIENT_IP_HEADER=CF-Connecting-IP so each visitor is counted by their own address.

A first sign-in creates an unapproved user and no session. An admin approves them over SSH:

    python -m astras_recipe_app.manage_users --prototype pending
    python -m astras_recipe_app.manage_users --prototype approve 3

Run it on your own computer, after filling in the Cognito settings in `.env`:

    python -m uvicorn astras_recipe_app.signin_prototype:app --host 127.0.0.1 --port 8000

then open http://localhost:8000/ (Cognito allows plain http only for "localhost").
"""

import logging
import os
import time
from collections.abc import Callable, Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from fastapi.templating import Jinja2Templates

from astras_recipe_app import cognito_auth, csrf, rate_limits, sessions, webapp_db
from astras_recipe_app.config_utils import (
    DEFAULT_CONFIG_PATH,
    ConfigError,
    load_config,
    require_path,
)
from astras_recipe_app.logging_utils import configure_logging_from_config

logger = logging.getLogger(__name__)

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
TEMPLATE = "signin_prototype_template.html"
PRIVACY_TEMPLATE = "privacy_template.html"
templates = Jinja2Templates(directory=str(TEMPLATE_DIR))

LOGIN_PATHS = frozenset({"/login", cognito_auth.CALLBACK_PATH})
ALWAYS_OPEN = frozenset({"/health"})  # cheap, says nothing, and the server's checks use it
DENIED_CATEGORIES = {401: "invalid_session", 403: "forbidden"}
TRUSTED_IP_HEADER_ENV = "TRUSTED_CLIENT_IP_HEADER"


def get_db(request: Request):
    """Per-request SQLite connection, never shared between requests."""
    conn = webapp_db.connect(request.app.state.db_path, any_thread=True)
    try:
        yield conn
    finally:
        conn.close()


DbConn = Annotated[webapp_db.Connection, Depends(get_db)]


def signed_in_user(request: Request, conn: DbConn) -> webapp_db.Row | None:
    """The approved user this request's session belongs to, or None."""
    return sessions.current_user(conn, request.cookies.get(sessions.COOKIE_NAME))


MaybeUser = Annotated[webapp_db.Row | None, Depends(signed_in_user)]


def page(
    request: Request,
    heading: str,
    *,
    message: str = "",
    user: webapp_db.Row | None = None,
    show_sign_in: bool = False,
    status_code: int = 200,
) -> HTMLResponse:
    """The one page template, filled in."""
    return templates.TemplateResponse(
        request,
        TEMPLATE,
        {"heading": heading, "message": message, "user": user, "show_sign_in": show_sign_in},
        status_code=status_code,
    )


def not_signed_in(request: Request) -> HTMLResponse:
    """A 401 page for someone who isn't signed in (or whose session ended)."""
    return page(
        request,
        "Please sign in",
        message="You need to sign in to see this page.",
        show_sign_in=True,
        status_code=401,
    )


def too_many_requests(decision: rate_limits.Decision) -> PlainTextResponse:
    """The minimal reply for a request over a limit: no page, no database work."""
    return PlainTextResponse(
        "Too many requests. Please wait a minute and try again.",
        status_code=429,
        headers={"Retry-After": str(decision.retry_after)},
    )


def create_app(
    config: dict[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
    *,
    post_form: cognito_auth.PostForm | None = None,
    signing_key: cognito_auth.SigningKey | None = None,
    clock: Callable[[], float] | None = None,
) -> FastAPI:
    """Build the prototype app.

    Args:
        config: The settings; loaded from the config file (which also reads `.env`) when None.
        env: Where the Cognito settings are read from; the process environment when None.
        post_form, signing_key: Replace the calls to Cognito; for tests only.
        clock: The time in seconds for the request limits; for tests only.

    Returns:
        The app. Starting it raises cognito_auth.SettingsError if a Cognito setting is
        missing or unsafe, and ConfigError if `paths.signin_db` isn't set or the
        `rate_limits` section is wrong, so it never runs without real sign-in and limits.
    """

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        app_config = config if config is not None else load_config(DEFAULT_CONFIG_PATH)
        configure_logging_from_config(app_config)
        environment = env if env is not None else os.environ
        application.state.settings = cognito_auth.settings_from_env(environment)
        application.state.db_path = require_path(app_config, "signin_db")
        try:
            limits = rate_limits.limits_from_config(app_config.get("rate_limits"))
        except ValueError as error:
            raise ConfigError(str(error)) from error
        application.state.limiter = rate_limits.RateLimiter(limits, clock or time.monotonic)
        application.state.trusted_ip_header = environment.get(TRUSTED_IP_HEADER_ENV) or None
        webapp_db.init_db(application.state.db_path).close()
        yield

    application = FastAPI(
        title="Family Recipes sign-in prototype",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    cognito_options: dict[str, Callable[..., Any]] = {}
    if post_form is not None:
        cognito_options["post_form"] = post_form
    if signing_key is not None:
        cognito_options["signing_key"] = signing_key

    @application.middleware("http")
    async def guard(request: Request, call_next: Callable[..., Any]) -> Response:
        """Request limits first, then refuse forged posts, then count what was refused."""
        state = request.app.state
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
        settings: cognito_auth.CognitoSettings = state.settings
        if not csrf.is_same_origin(request.method, request.headers, settings.app_base_url):
            limiter.record("forbidden", client)
            logger.info("Refused a %s to %s from another site", request.method, path)
            return JSONResponse({"detail": "Forbidden"}, status_code=403)
        response = await call_next(request)
        category = DENIED_CATEGORIES.get(response.status_code)
        if category:
            limiter.record(category, client)
        return response

    @application.get("/", response_class=HTMLResponse)
    def home(request: Request, user: MaybeUser) -> HTMLResponse:
        """Public: a sign-in link, or who you are."""
        return page(request, "Family Recipes", user=user, show_sign_in=user is None)

    @application.get("/health")
    def health() -> dict[str, str]:
        """Public: the app is running. Says nothing else."""
        return {"status": "ok"}

    @application.get("/privacy", response_class=HTMLResponse)
    def privacy(request: Request) -> HTMLResponse:
        """Public: the privacy policy."""
        return templates.TemplateResponse(request, PRIVACY_TEMPLATE)

    @application.get("/login")
    def login(request: Request, user: MaybeUser) -> Response:
        """Send the browser to Cognito to sign in (or straight on, if already signed in)."""
        if user is not None:
            return RedirectResponse("/protected", status_code=303)
        settings: cognito_auth.CognitoSettings = request.app.state.settings
        url, cookie = cognito_auth.start_login(settings)
        response = RedirectResponse(url, status_code=303)
        response.set_cookie(value=cookie, **cognito_auth.login_cookie_settings(settings))
        return response

    @application.get(cognito_auth.CALLBACK_PATH)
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
            response = page(
                request, "Signing in failed", message=str(error), show_sign_in=True, status_code=400
            )
            response.delete_cookie(cognito_auth.LOGIN_COOKIE_NAME, path="/")
            return response
        user = webapp_db.user_for_identity(
            conn, identity.issuer, identity.subject, identity.email, identity.name
        )
        if not user["is_approved"]:
            logger.info("User %s signed in but is not approved yet", user["id"])
            response = page(
                request,
                "Waiting for approval",
                message="You signed in, but an admin still needs to approve you. "
                "Try again after they have.",
                status_code=403,
            )
        else:
            token = sessions.start_session(conn, user["id"])
            response = RedirectResponse("/protected", status_code=303)
            response.set_cookie(value=token, **sessions.cookie_settings(settings.secure_cookies))
            logger.info("User %s signed in", user["id"])
        response.delete_cookie(cognito_auth.LOGIN_COOKIE_NAME, path="/")
        return response

    @application.get("/me")
    def me(user: MaybeUser) -> JSONResponse:
        """Your identity, for checking who the app thinks you are."""
        if user is None:
            return JSONResponse({"detail": "Not signed in"}, status_code=401)
        return JSONResponse(
            {
                "id": user["id"],
                "name": user["name"],
                "email": user["email"],
                "is_admin": bool(user["is_admin"]),
            }
        )

    @application.get("/protected", response_class=HTMLResponse)
    def protected(request: Request, user: MaybeUser) -> HTMLResponse:
        """Your greeting, using the name stored here (not Cognito's)."""
        if user is None:
            return not_signed_in(request)
        return page(request, f"Hello, {user['name']}!", user=user)

    @application.post("/logout")
    def logout(request: Request, conn: DbConn) -> Response:
        """Sign out: end this session, then end the Cognito sign-in too."""
        settings: cognito_auth.CognitoSettings = request.app.state.settings
        sessions.end_session(conn, request.cookies.get(sessions.COOKIE_NAME))
        response = RedirectResponse(cognito_auth.logout_url(settings), status_code=303)
        response.delete_cookie(sessions.COOKIE_NAME, path="/")
        return response

    return application


app = create_app()
