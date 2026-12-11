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

    python import_recipes_to_db.py

Then run the app (its database persists between runs; it is not rebuilt
on every server start):

    python -m uvicorn webapp:app --reload --host 127.0.0.1

(the plain `uvicorn` command may not be on PATH depending on how it was
installed -- `python -m uvicorn` always works since it just asks the
current Python interpreter to run the module it just installed)

Then open http://127.0.0.1:8000/
"""

import sqlite3
from collections import defaultdict
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

import webapp_db
from config_utils import load_config
from logging_utils import configure_logging
from render_recipe_html import build_instruction_blocks, format_quantity

CONFIG_PATH = "config.yaml"

config = load_config(CONFIG_PATH)
DB_PATH = Path(config["paths"].get("webapp_db", "../data/webapp.db"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging(config.get("logging", {}).get("level", "INFO"))
    # Only ensures the schema exists so a brand-new database file is
    # queryable instead of erroring -- does NOT import/refresh recipe
    # data. That's a separate, explicit step: python import_recipes_to_db.py
    conn = webapp_db.init_db(DB_PATH)
    conn.close()
    yield


app = FastAPI(title="Family Recipes", lifespan=lifespan)

templates = Jinja2Templates(directory=".")
templates.env.filters["qty"] = format_quantity


def get_db():
    """Per-request SQLite connection (sqlite3 connections aren't safe to
    share across the threadpool FastAPI runs sync routes in)."""
    conn = webapp_db.connect(DB_PATH)
    try:
        yield conn
    finally:
        conn.close()


# FastAPI's recommended form for dependencies (avoids a function call in a default argument).
DbConn = Annotated[sqlite3.Connection, Depends(get_db)]


@app.get("/")
def home():
    return RedirectResponse(url="/recipes")


@app.get("/recipes", response_class=HTMLResponse)
def recipe_list(request: Request, conn: DbConn):
    grouped = defaultdict(list)
    for row in webapp_db.list_recipes(conn):
        grouped[row["meal_type"]].append(row)

    return templates.TemplateResponse(
        request,
        "recipe_list_template.html",
        {"grouped": dict(sorted(grouped.items()))},
    )


@app.get("/recipes/{recipe_id}", response_class=HTMLResponse)
def recipe_detail(request: Request, recipe_id: str, conn: DbConn):
    recipe = webapp_db.get_recipe(conn, recipe_id)
    if recipe is None:
        raise HTTPException(status_code=404, detail="Recipe not found")

    recipe["instruction_blocks"] = build_instruction_blocks(recipe.get("instructions", []))

    return templates.TemplateResponse(
        request,
        "recipe_html_template.html",
        {"recipe": recipe},
    )
