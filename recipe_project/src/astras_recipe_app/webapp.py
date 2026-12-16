"""
Local recipe browser (MVP).

Read-only: lists recipes and shows recipe detail pages, reusing the same
Jinja2 template render_recipe_html.py uses for static HTML export. No
auth, no upload, no cloud -- this is Implementation Order step 2 of
docs/recipe_app_aws_hosting_plan.md. Everything after this (ownership,
upload, sharing, deploy) builds on top of it.

Authentication is intentionally out of scope for this local-only
placeholder. Keep the server bound to 127.0.0.1; do not expose it on a
network or deploy it publicly until authentication and authorization are
implemented.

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

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from astras_recipe_app import webapp_db
from astras_recipe_app.config_utils import DEFAULT_CONFIG_PATH, load_config, require_path
from astras_recipe_app.logging_utils import configure_logging_from_config
from astras_recipe_app.render_recipe_html import build_instruction_blocks, format_quantity

TEMPLATE_DIR = Path(__file__).resolve().parent

templates = Jinja2Templates(directory=str(TEMPLATE_DIR))
templates.env.filters["qty"] = format_quantity

router = APIRouter()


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


@router.get("/")
def home() -> RedirectResponse:
    """Send the home page to the recipe list."""
    return RedirectResponse(url="/recipes")


@router.get("/recipes", response_class=HTMLResponse)
def recipe_list(request: Request, conn: DbConn) -> HTMLResponse:
    """The recipe list page, with recipes grouped by meal type."""
    grouped = defaultdict(list)
    for row in webapp_db.list_recipes(conn):
        grouped[row["meal_type"]].append(row)

    return templates.TemplateResponse(
        request,
        "recipe_list_template.html",
        {"grouped": dict(sorted(grouped.items()))},
    )


@router.get("/recipes/{recipe_id}", response_class=HTMLResponse)
def recipe_detail(request: Request, recipe_id: str, conn: DbConn) -> HTMLResponse:
    """One recipe's page.

    Raises:
        HTTPException: 404 when there is no recipe with this id.
    """
    recipe = webapp_db.get_recipe(conn, recipe_id)
    if recipe is None:
        raise HTTPException(status_code=404, detail="Recipe not found")

    recipe["instruction_blocks"] = build_instruction_blocks(recipe.get("instructions", []))

    return templates.TemplateResponse(
        request,
        "recipe_html_template.html",
        {"recipe": recipe},
    )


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
        # Only ensures the schema exists; recipe import is a separate, explicit step.
        conn = webapp_db.init_db(app_db_path)
        conn.close()
        yield

    application = FastAPI(title="Family Recipes", lifespan=lifespan)
    application.include_router(router)
    return application


app = create_app()
