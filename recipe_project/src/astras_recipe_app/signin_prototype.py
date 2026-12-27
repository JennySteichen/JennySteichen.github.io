"""
The sign-in prototype: two test users sign in through Amazon Cognito and see a greeting.

It proves the real sign-in end to end (signin_routes.py, sessions.py, the users table)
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

The sign-in pages, the request limits and the check for forged posts are shared with the
recipe app: see signin_routes.py.

A first sign-in creates an unapproved user and no session. An admin approves them over SSH:

    python -m astras_recipe_app.manage_users --prototype pending
    python -m astras_recipe_app.manage_users --prototype approve 3

Run it on your own computer, after filling in the Cognito settings in `.env`:

    python -m uvicorn astras_recipe_app.signin_prototype:app --host 127.0.0.1 --port 8000

then open http://localhost:8000/ (Cognito allows plain http only for "localhost").
"""

import os
from collections.abc import Callable, Mapping
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse

from astras_recipe_app import cognito_auth, signin_routes, webapp_db
from astras_recipe_app.config_utils import DEFAULT_CONFIG_PATH, load_config, require_path
from astras_recipe_app.logging_utils import configure_logging_from_config
from astras_recipe_app.signin_routes import SessionUser

TEMPLATE = "signin_prototype_template.html"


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
    return signin_routes.templates.TemplateResponse(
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
        signin_routes.start(application, app_config, env if env is not None else os.environ, clock)
        application.state.db_path = require_path(app_config, "signin_db")
        webapp_db.init_db(application.state.db_path).close()
        yield

    application = FastAPI(
        title="Family Recipes sign-in prototype",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    signin_routes.add_guard(application)
    application.include_router(signin_routes.public_router)
    application.include_router(
        signin_routes.cognito_router(
            page, "/protected", post_form=post_form, signing_key=signing_key
        )
    )

    @application.get("/", response_class=HTMLResponse)
    def home(request: Request, user: SessionUser) -> HTMLResponse:
        """Public: a sign-in link, or who you are."""
        return page(request, "Family Recipes", user=user, show_sign_in=user is None)

    @application.get("/me")
    def me(user: SessionUser) -> JSONResponse:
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
    def protected(request: Request, user: SessionUser) -> HTMLResponse:
        """Your greeting, using the name stored here (not Cognito's)."""
        if user is None:
            return not_signed_in(request)
        return page(request, f"Hello, {user['name']}!", user=user)

    return application


app = create_app()
