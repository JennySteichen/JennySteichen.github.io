"""
Local recipe browser (MVP).

Lists recipes and shows recipe detail pages, reusing the same Jinja2 template
render_recipe_html.py uses for static HTML export. No upload, no cloud -- this is
Implementation Order step 2 of docs/recipe_app_aws_hosting_plan.md. Everything
after this (upload, editing, deploy) builds on top of it.

Sign-in is a stand-in (see auth.py): pick a user, no password. Keep the
server bound to 127.0.0.1; do not expose it on a network or deploy it publicly
until Cognito replaces it. Each recipe has an owner and is `private` (only its
owner sees it) or `family` (everyone signed in sees it); the list and detail
pages show only what the signed-in user may see.

Adding recipes and running the web app are deliberately two separate
steps. This file only ever *reads* from data/webapp.db -- it never
imports or rewrites it. Populate/refresh the database with:

    python -m astras_recipe_app.import_recipes_to_db

Then run the app (its database persists between runs; it is not rebuilt
on every server start):

    python -m uvicorn astras_recipe_app.webapp:app --reload --host 127.0.0.1

(the plain `uvicorn` command may not be on PATH depending on how it was
installed -- `python -m uvicorn` always works since it just asks the
current Python interpreter to run the module it just installed)

Then open http://127.0.0.1:8000/
"""

from collections import defaultdict
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException

from astras_recipe_app import auth, recipe_edit, webapp_db
from astras_recipe_app.config_utils import DEFAULT_CONFIG_PATH, load_config, require_path
from astras_recipe_app.logging_utils import configure_logging_from_config
from astras_recipe_app.render_recipe_html import (
    build_instruction_blocks,
    format_quantity,
    star_text,
)

TEMPLATE_DIR = Path(__file__).resolve().parent

templates = Jinja2Templates(directory=str(TEMPLATE_DIR))
templates.env.filters["qty"] = format_quantity
templates.env.filters["stars"] = star_text

router = APIRouter()

# How each stored experience reads on the page. The contributor can choose all four; everyone
# else is offered the ones that fit someone trying another person's recipe.
EXPERIENCE_LABELS = {
    "made_often": "Made many times",
    "made_once": "Made once",
    "recommended": "Someone else made it and recommended it",
    "to_try": "Want to try",
}
LIST_FILTERS = {
    "stars5": "My 5 stars",
    "made_often": "Made many times",
    "want_to_try": "Want to try",
}


def experience_choices(is_contributor: bool) -> list[tuple[str, str]]:
    """The (stored value, label) pairs offered in the experience menu."""
    return [
        (value, EXPERIENCE_LABELS[value])
        for value in webapp_db.EXPERIENCES
        if is_contributor or value not in webapp_db.CONTRIBUTOR_ONLY_EXPERIENCES
    ]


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


def get_current_user(request: Request, conn: DbConn) -> webapp_db.Row:
    """The signed-in user.

    Raises:
        auth.NotSignedIn: There is no valid sign-in; the app redirects to the login page.
    """
    user_id = auth.read_session(request.cookies.get(auth.COOKIE_NAME), request.app.state.secret)
    user = webapp_db.get_user(conn, user_id) if user_id is not None else None
    if user is None:
        raise auth.NotSignedIn
    return user


CurrentUser = Annotated[webapp_db.Row, Depends(get_current_user)]


def redirect(url: str) -> RedirectResponse:
    """A redirect that turns a POST into a GET (303)."""
    return RedirectResponse(url=url, status_code=303)


@router.get("/")
def home() -> RedirectResponse:
    """Send the home page to the recipe list."""
    return RedirectResponse(url="/recipes")


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, conn: DbConn) -> HTMLResponse:
    """The stand-in sign-in page: the users to pick from (none unless `auth.mode` is dev)."""
    dev_login = request.app.state.auth_mode == auth.DEV_MODE
    users = webapp_db.list_users(conn) if dev_login else []
    return templates.TemplateResponse(
        request, "login_template.html", {"dev_login": dev_login, "users": users}
    )


@router.post("/login")
async def login(request: Request, conn: DbConn) -> Response:
    """Sign in as the chosen user (stand-in sign-in; dev mode only).

    Raises:
        HTTPException: 403 when stand-in sign-in is off; 400 for a user that doesn't exist.
    """
    if request.app.state.auth_mode != auth.DEV_MODE:
        raise HTTPException(status_code=403, detail="Sign-in is not available")
    fields = parse_qs((await request.body()).decode("utf-8", errors="replace"))
    raw_id = (fields.get("user_id") or [""])[0]
    user = webapp_db.get_user(conn, int(raw_id)) if raw_id.isdigit() else None
    if user is None:
        raise HTTPException(status_code=400, detail="Unknown user")
    response = redirect("/recipes")
    response.set_cookie(
        auth.COOKIE_NAME,
        auth.make_session(user["id"], request.app.state.secret),
        httponly=True,
        samesite="lax",
    )
    return response


@router.post("/logout")
def logout() -> Response:
    """Sign out and go to the login page."""
    response = redirect("/login")
    response.delete_cookie(auth.COOKIE_NAME)
    return response


@router.get("/recipes", response_class=HTMLResponse)
def recipe_list(
    request: Request, conn: DbConn, user: CurrentUser, show: str | None = None
) -> HTMLResponse:
    """The recipe list page: the recipes this user may see, grouped by meal type.

    `?show=` narrows it to the user's own marks: `stars5`, `made_often` or `want_to_try`.

    Raises:
        HTTPException: 400 for a `show` value that isn't one of those.
    """
    if show is not None and show not in LIST_FILTERS:
        raise HTTPException(status_code=400, detail="Unknown filter")
    grouped = defaultdict(list)
    for row in webapp_db.list_recipes_for(conn, user["id"], show):
        grouped[row["meal_type"]].append(row)

    return templates.TemplateResponse(
        request,
        "recipe_list_template.html",
        {
            "grouped": dict(sorted(grouped.items())),
            "user": user,
            "filters": LIST_FILTERS,
            "show": show,
        },
    )


@router.get("/recipes/{recipe_id}", response_class=HTMLResponse)
def recipe_detail(
    request: Request, recipe_id: str, conn: DbConn, user: CurrentUser
) -> HTMLResponse:
    """One recipe's page.

    Raises:
        HTTPException: 404 when there is no recipe with this id, or this user may not see it
            (the same answer for both, so a private recipe's existence isn't given away).
    """
    recipe = webapp_db.get_recipe_for(conn, recipe_id, user["id"])
    if recipe is None:
        raise HTTPException(status_code=404, detail="Recipe not found")

    recipe["instruction_blocks"] = build_instruction_blocks(recipe.get("instructions", []))

    marks = webapp_db.public_marks(conn, recipe_id)
    return templates.TemplateResponse(
        request,
        "recipe_html_template.html",
        {
            "recipe": recipe,
            "user": user,
            "my_mark": webapp_db.get_mark(conn, user["id"], recipe_id),
            "experience_choices": experience_choices(recipe["is_owner"]),
            "experience_labels": EXPERIENCE_LABELS,
            "contributor_mark": next((m for m in marks if m["is_owner"] and m["experience"]), None),
            "family_marks": [m for m in marks if not m["is_owner"]],
        },
    )


def owned_recipe(conn: webapp_db.Connection, recipe_id: str, user: webapp_db.Row) -> dict:
    """The recipe as stored, for its owner to edit.

    Raises:
        HTTPException: 404 when the user may not see it, 403 when they can see it but don't
            own it.
    """
    visible = webapp_db.get_recipe_for(conn, recipe_id, user["id"])
    if visible is None:
        raise HTTPException(status_code=404, detail="Recipe not found")
    if not visible["is_owner"]:
        raise HTTPException(status_code=403, detail="Only the owner can edit this recipe")
    stored = webapp_db.get_recipe(conn, recipe_id)
    assert stored is not None  # it was just found
    return stored


def edit_page(
    request: Request,
    recipe: dict,
    user: webapp_db.Row,
    values: dict[str, str],
    errors: dict[str, str] | None = None,
    warnings: dict[str, str] | None = None,
    notice: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    """The edit form with the given text in its fields and any messages."""
    return templates.TemplateResponse(
        request,
        "edit_template.html",
        {
            "recipe_id": recipe["id"],
            "recipe_title": recipe["title"],
            "user": user,
            "values": values,
            "errors": errors or {},
            "warnings": warnings or {},
            "notice": notice,
        },
        status_code=status_code,
    )


@router.get("/recipes/{recipe_id}/edit", response_class=HTMLResponse)
def edit_form(request: Request, recipe_id: str, conn: DbConn, user: CurrentUser) -> HTMLResponse:
    """The edit form for a recipe, filled in; only its owner may open it."""
    recipe = owned_recipe(conn, recipe_id, user)
    values = recipe_edit.recipe_to_form(recipe)
    cleaned, _ = recipe_edit.parse_form(values)
    return edit_page(request, recipe, user, values, warnings=recipe_edit.warnings_for(cleaned))


@router.post("/recipes/{recipe_id}/edit")
async def save_edit(request: Request, recipe_id: str, conn: DbConn, user: CurrentUser) -> Response:
    """Check and save an edited recipe; only its owner may.

    A missing title or ingredient shows the form again with what to fix (status 422), and
    nothing is saved. Anything else is saved; if something looks off (no steps, no servings, a
    title like a page header) the form stays open with a note, otherwise the recipe page opens.
    """
    recipe = owned_recipe(conn, recipe_id, user)
    fields = parse_qs(
        (await request.body()).decode("utf-8", errors="replace"), keep_blank_values=True
    )
    typed = {name: (fields.get(name) or [""])[0] for name in recipe_edit.FIELDS}
    cleaned, errors = recipe_edit.parse_form(typed)
    if errors:
        return edit_page(request, recipe, user, typed, errors=errors, status_code=422)

    edited = recipe_edit.apply_edit(recipe, cleaned)
    webapp_db.update_recipe(conn, recipe_id, user["id"], edited)
    warnings = recipe_edit.warnings_for(cleaned)
    if warnings:
        return edit_page(
            request,
            edited,
            user,
            recipe_edit.recipe_to_form(edited),
            warnings=warnings,
            notice="Saved. A few things to check:",
        )
    return redirect(f"/recipes/{recipe_id}")


@router.post("/recipes/{recipe_id}/visibility")
async def change_visibility(
    request: Request, recipe_id: str, conn: DbConn, user: CurrentUser
) -> Response:
    """Share a recipe with the family or make it private again; only its owner may.

    The form sends `visibility=family` or `visibility=private`.

    Raises:
        HTTPException: 404 when the user may not see the recipe, 403 when they can see it
            but don't own it, 400 for a setting that isn't `private` or `family`.
    """
    recipe = webapp_db.get_recipe_for(conn, recipe_id, user["id"])
    if recipe is None:
        raise HTTPException(status_code=404, detail="Recipe not found")
    if not recipe["is_owner"]:
        raise HTTPException(status_code=403, detail="Only the owner can change who sees a recipe")
    fields = parse_qs((await request.body()).decode("utf-8", errors="replace"))
    visibility = (fields.get("visibility") or [""])[0]
    if visibility not in webapp_db.VISIBILITIES:
        raise HTTPException(status_code=400, detail="Unknown sharing setting")
    webapp_db.set_visibility(conn, recipe_id, user["id"], visibility)
    return redirect(f"/recipes/{recipe_id}")


@router.post("/recipes/{recipe_id}/mark")
async def change_mark(
    request: Request, recipe_id: str, conn: DbConn, user: CurrentUser
) -> Response:
    """Save the user's experience and stars for a recipe, and whether each is shown.

    The form sends `experience` (a stored value or empty), `stars` (1 to 5 or empty) and the
    checkboxes `experience_public` and `stars_public`. Both empty removes the mark.

    Raises:
        HTTPException: 404 when the user may not see the recipe; 400 for a value the form
            wouldn't send, or one this user can't choose (stars from the contributor).
    """
    fields = parse_qs((await request.body()).decode("utf-8", errors="replace"))

    def first(name: str) -> str:
        return (fields.get(name) or [""])[0]

    raw_stars = first("stars")
    try:
        saved = webapp_db.set_mark(
            conn,
            user["id"],
            recipe_id,
            first("experience") or None,
            int(raw_stars) if raw_stars else None,
            experience_public=bool(first("experience_public")),
            stars_public=bool(first("stars_public")),
        )
    except ValueError as error:  # also int("abc")
        raise HTTPException(status_code=400, detail="That rating can't be saved") from error
    if not saved:
        raise HTTPException(status_code=404, detail="Recipe not found")
    return redirect(f"/recipes/{recipe_id}")


# What the error page says under its heading, by status code.
ERROR_EXPLANATIONS = {
    400: "Something was wrong with that request. Go back and try again.",
    403: "Only the owner of a recipe can do that.",
    404: "The link may be wrong, or the recipe may not be shared with you.",
}
DEFAULT_ERROR_EXPLANATION = "Something went wrong. Go back and try again."


async def show_error(request: Request, exc: Exception) -> Response:
    """A page a person can read for an error, when a browser asked; the plain JSON otherwise.

    Browsers send `Accept: text/html`; scripts and tests don't, and still get the short
    message in JSON.
    """
    if not isinstance(exc, StarletteHTTPException):
        raise exc
    if "text/html" not in request.headers.get("accept", ""):
        return await http_exception_handler(request, exc)
    heading = "Page not found" if exc.detail == "Not Found" else exc.detail
    return templates.TemplateResponse(
        request,
        "error_template.html",
        {
            "heading": heading,
            "explanation": ERROR_EXPLANATIONS.get(exc.status_code, DEFAULT_ERROR_EXPLANATION),
        },
        status_code=exc.status_code,
        headers=exc.headers,
    )


def send_to_login(_request: Request, _exc: Exception) -> Response:
    """Answer a request with no sign-in by redirecting to the login page."""
    return redirect("/login")


def create_app(
    config: dict[str, Any] | None = None,
    db_path: Path | None = None,
) -> FastAPI:
    """Build the web app.

    Args:
        config: The settings; loaded from the config file when None.
        db_path: The database file; `paths.webapp_db` from the config when None.

    Returns:
        The FastAPI app. Starting it creates the database schema but imports no recipes.
    """

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        app_config = config if config is not None else load_config(DEFAULT_CONFIG_PATH)
        configure_logging_from_config(app_config)
        app_db_path = db_path or require_path(app_config, "webapp_db")
        application.state.db_path = app_db_path
        application.state.auth_mode = (app_config.get("auth") or {}).get("mode")
        application.state.secret = auth.new_secret()
        # Only ensures the schema exists; recipe import is a separate, explicit step.
        conn = webapp_db.init_db(app_db_path)
        conn.close()
        yield

    application = FastAPI(title="Family Recipes", lifespan=lifespan)
    application.include_router(router)
    application.add_exception_handler(auth.NotSignedIn, send_to_login)
    application.add_exception_handler(StarletteHTTPException, show_error)
    return application


app = create_app()
