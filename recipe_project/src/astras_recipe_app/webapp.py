"""
Local recipe browser (MVP).

Lists recipes and shows recipe detail pages, reusing the same Jinja2 template
render_recipe_html.py uses for static HTML export. No upload, no cloud -- this is
Implementation Order step 2 of docs/recipe_app_aws_hosting_plan.md. Everything
after this (upload, editing, deploy) builds on top of it.

How people sign in is `auth.mode` in config.yaml (see auth.py). `cognito` is the real sign-in,
with the request limits and the check for forged posts in front of every page
(signin_routes.py); it needs the Cognito settings in `.env`. `dev` is a stand-in with no
password, for your own computer only: keep the server bound to 127.0.0.1. The app doesn't
start without one of them, or with `dev` on a server. Each recipe has an owner and is
`private` (only its owner sees it) or `family` (everyone signed in sees it); the list and
detail pages show only what the signed-in user may see.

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

Then open http://localhost:8000/ (Cognito allows plain http only for "localhost").
"""

import json
import logging
import os
from collections import defaultdict
from collections.abc import Callable, Mapping
from contextlib import asynccontextmanager
from difflib import SequenceMatcher
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import parse_qs, quote

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException

from astras_recipe_app import (
    auth,
    cognito_auth,
    photo_cleanup,
    photo_queue,
    recipe_edit,
    recipe_merge,
    recipe_photo,
    recipe_text,
    sessions,
    signin_routes,
    webapp_db,
)
from astras_recipe_app.config_utils import DEFAULT_CONFIG_PATH, load_config, require_path
from astras_recipe_app.dietary_rules import shown_tags
from astras_recipe_app.formatting_utils import load_categories
from astras_recipe_app.logging_utils import configure_logging_from_config
from astras_recipe_app.render_recipe_html import (
    build_instruction_blocks,
    format_quantity,
    star_text,
)
from astras_recipe_app.signin_routes import DbConn

logger = logging.getLogger(__name__)

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
STATIC_DIR = TEMPLATE_DIR.with_name("static")

templates = Jinja2Templates(directory=str(TEMPLATE_DIR))
templates.env.filters["qty"] = format_quantity
templates.env.filters["stars"] = star_text

router = APIRouter()
dev_router = APIRouter()  # the stand-in sign-in; added to the app in dev mode only

# How each stored experience reads on the page. The contributor can choose all four; everyone
# else is offered the ones that fit someone trying another person's recipe.
EXPERIENCE_LABELS = {
    "made_often": "Made many times",
    "made_once": "Made once",
    "recommended": "Someone else made it",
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


def signed_in_user(request: Request, conn: DbConn) -> webapp_db.Row | None:
    """The signed-in user, or None."""
    if request.app.state.auth_mode == auth.COGNITO_MODE:
        return sessions.current_user(conn, request.cookies.get(sessions.COOKIE_NAME))
    user_id = auth.read_session(request.cookies.get(auth.COOKIE_NAME), request.app.state.secret)
    return webapp_db.get_user(conn, user_id) if user_id is not None else None


MaybeUser = Annotated[webapp_db.Row | None, Depends(signed_in_user)]


def get_current_user(user: MaybeUser) -> webapp_db.Row:
    """The signed-in user.

    Raises:
        auth.NotSignedIn: There is no valid sign-in; the app asks the person to sign in.
    """
    if user is None:
        raise auth.NotSignedIn
    return user


CurrentUser = Annotated[webapp_db.Row, Depends(get_current_user)]


def redirect(url: str) -> RedirectResponse:
    """A redirect that turns a POST into a GET (303)."""
    return RedirectResponse(url=url, status_code=303)


def sign_in_page(
    request: Request,
    heading: str,
    *,
    message: str = "",
    show_sign_in: bool = False,
    status_code: int = 200,
) -> HTMLResponse:
    """A page for someone who isn't signed in: a message and, when asked for, a sign-in link."""
    return templates.TemplateResponse(
        request,
        "sign_in_template.html",
        {"heading": heading, "message": message, "show_sign_in": show_sign_in},
        status_code=status_code,
    )


@router.get("/")
def home(request: Request, user: MaybeUser) -> Response:
    """The recipe list for someone signed in; a welcome page with a sign-in link if not.

    With the stand-in sign-in there is no welcome page: /recipes sends them to its login page.
    """
    if user is None and request.app.state.auth_mode == auth.COGNITO_MODE:
        return sign_in_page(
            request,
            "Family Recipes",
            message="A private site for sharing recipes within a family.",
            show_sign_in=True,
        )
    return RedirectResponse(url="/recipes")


@dev_router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, conn: DbConn) -> HTMLResponse:
    """The stand-in sign-in page: the users to pick from."""
    return templates.TemplateResponse(
        request, "login_template.html", {"users": webapp_db.list_users(conn)}
    )


@dev_router.post("/login")
async def login(request: Request, conn: DbConn) -> Response:
    """Sign in as the chosen user (stand-in sign-in).

    Raises:
        HTTPException: 400 for a user that doesn't exist.
    """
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


@dev_router.post("/logout")
def logout() -> Response:
    """Sign out of the stand-in and go to its login page."""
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
            "photo_upload": request.app.state.photo_upload,
        },
    )


DEFAULT_SECTION = "Other"


def chosen_section(request: Request, chosen: object) -> str:
    """The section a form sent, or DEFAULT_SECTION when it isn't one of the choices."""
    choices = request.app.state.categories
    return chosen if isinstance(chosen, str) and chosen in choices else DEFAULT_SECTION


# These come before /recipes/{recipe_id}, which would otherwise take "new" for an id.
@router.get("/recipes/new", response_class=HTMLResponse)
def new_recipe_form(request: Request, user: CurrentUser) -> HTMLResponse:
    """The edit form, empty, for typing in a new recipe."""
    values = dict.fromkeys(recipe_edit.FIELDS, "") | recipe_edit.nutrition_to_form(None)
    return edit_page(request, None, user, request.app.state.categories, values)


@router.post("/recipes/new")
async def save_new_recipe(request: Request, conn: DbConn, user: CurrentUser) -> Response:
    """Check and save a typed-in recipe: private, and owned by the person who typed it.

    A missing title, category or ingredient shows the form again with what to fix (status
    422), and nothing is saved. Saving the same recipe twice, as a double click does, opens
    the one already saved.
    """
    sections = request.app.state.categories
    typed = await typed_fields(request)
    if typed["meal_type"] not in sections:
        typed["meal_type"] = ""
    cleaned, errors = recipe_edit.parse_form(typed)
    if not typed["meal_type"]:
        errors["meal_type"] = "Choose a category."
    if errors:
        return edit_page(request, None, user, sections, typed, errors=errors, status_code=422)
    recipe_id = save_once(conn, recipe_edit.new_recipe(cleaned, user["name"]), user)
    return redirect(f"/recipes/{recipe_id}?saved=1")


def save_once(conn: webapp_db.Connection, recipe: dict, user: webapp_db.Row) -> str:
    """Save a new recipe, private to this user, unless they already have the very same one, as
    after a double click. Returns the id of the one they have."""
    same_id = webapp_db.owned_recipe_with_hash(conn, user["id"], recipe["content_hash"])
    same = webapp_db.get_recipe(conn, same_id) if same_id else None
    # The hash leaves out notes, tags and the like, so compare everything that was typed.
    if same and recipe_edit.recipe_to_form(same) == recipe_edit.recipe_to_form(recipe):
        return same["id"]
    webapp_db.create_recipe(conn, recipe, user["id"])
    return recipe["id"]


def text_page(
    request: Request,
    user: webapp_db.Row,
    problem: str | None = None,
    text: str = "",
    section: str = DEFAULT_SECTION,
    status_code: int = 200,
) -> HTMLResponse:
    """The page for adding a recipe from text, with what went wrong if something did."""
    return templates.TemplateResponse(
        request,
        "text_template.html",
        {
            "user": user,
            "sections": request.app.state.categories,
            "section": section,
            "problem": problem,
            "text": text,
        },
        status_code=status_code,
    )


@router.get("/recipes/from-text", response_class=HTMLResponse)
def text_form(request: Request, user: CurrentUser) -> HTMLResponse:
    """The page for adding a recipe by pasting it or from a text file."""
    return text_page(request, user)


@router.post("/recipes/from-text")
async def add_from_text(request: Request, conn: DbConn, user: CurrentUser) -> Response:
    """Sort pasted text or a text file into a private draft and open it in the edit form.

    When it can't be used, the page comes back (status 400) with a plain message, and the
    pasted text and the section kept.
    """
    form = await request.form()
    pasted, file = form.get("text"), form.get("file")
    text = pasted if isinstance(pasted, str) else ""
    section = chosen_section(request, form.get("section"))
    name = None
    try:
        if isinstance(file, UploadFile) and file.filename:
            if text.strip():
                raise recipe_text.TextError("Paste the recipe or choose a file, not both.")
            name = file.filename
            source = recipe_text.decode_file(await file.read(recipe_text.MAX_FILE_BYTES + 1))
        else:
            source = text
        recipe = await run_in_threadpool(
            recipe_text.draft_from_text, source, section, user["name"], name
        )
    except recipe_text.TextError as error:
        return text_page(request, user, str(error), text, section, 400)
    return redirect(f"/recipes/{save_once(conn, recipe, user)}/edit?new=text")


@router.get("/recipes/{recipe_id}", response_class=HTMLResponse)
def recipe_detail(
    request: Request,
    recipe_id: str,
    conn: DbConn,
    user: CurrentUser,
    saved: str | None = None,
    merged: str | None = None,
    photo_deleted: str | None = None,
) -> HTMLResponse:
    """One recipe's page.

    `?merged=1` (where a merge sends the owner) says the other copy was folded in.
    `?saved=1` (where a save sends the owner) adds a "Saved." note, with anything worth
    checking in the recipe and a link to edit it again. If the recipe still has the photo it
    was read from, the note offers to delete it.
    `?photo_deleted=1` (where that sends the owner) says the photo is gone.

    Raises:
        HTTPException: 404 when there is no recipe with this id, or this user may not see it
            (the same answer for both, so a private recipe's existence isn't given away).
    """
    recipe = webapp_db.get_recipe_for(conn, recipe_id, user["id"])
    if recipe is None:
        raise HTTPException(status_code=404, detail="Recipe not found")

    recipe["instruction_blocks"] = build_instruction_blocks(recipe.get("instructions", []))

    to_check: dict[str, str] = {}
    if saved and recipe["is_owner"]:
        cleaned, _ = recipe_edit.parse_form(recipe_edit.recipe_to_form(recipe))
        to_check = recipe_edit.warnings_for(cleaned)
    recipe["tags"] = shown_tags(recipe)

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
            "family_marks": [m for m in marks if not m["is_owner"] or m["stars"]],
            "just_saved": bool(saved) and recipe["is_owner"],
            "just_merged": bool(merged) and recipe["is_owner"],
            "photo_deleted": bool(photo_deleted) and recipe["is_owner"],
            "has_photo": webapp_db.get_photo_file(conn, recipe_id, user["id"]) is not None,
            "photo_days": request.app.state.photo_days,
            "to_check": to_check,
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


def section_choices(request: Request, current: str) -> list[str]:
    """The standard categories to pick from, plus the recipe's own if it isn't one of them
    (an old category stays selectable until the person moves the recipe)."""
    choices: list[str] = request.app.state.categories
    return choices if current in choices else [current, *choices]


async def typed_fields(request: Request) -> dict[str, str]:
    """What the person typed in each field of the edit form; blank for a missing one, except
    that nutrition fields that weren't sent are left out."""
    fields = parse_qs(
        (await request.body()).decode("utf-8", errors="replace"), keep_blank_values=True
    )
    sent = [name for name in recipe_edit.NUTRITION_FORM_FIELDS if name in fields]
    return {name: (fields.get(name) or [""])[0] for name in (*recipe_edit.FIELDS, *sent)}


def edit_page(
    request: Request,
    recipe: dict | None,
    user: webapp_db.Row,
    sections: list[str],
    values: dict[str, str],
    errors: dict[str, str] | None = None,
    warnings: dict[str, str] | None = None,
    status_code: int = 200,
    came_from: str | None = None,
    has_photo: bool = False,
    is_draft: bool = False,
) -> HTMLResponse:
    """The edit form with the given text in its fields and any messages; for a new recipe
    when `recipe` is None.

    `has_photo` shows the photo the recipe was read from beside the form; `came_from`
    ("photo" or "text") adds the note saying where a new draft came from; `is_draft` makes
    Cancel throw away a draft that was never saved.
    """
    return templates.TemplateResponse(
        request,
        "edit_template.html",
        {
            "recipe_id": recipe["id"] if recipe else None,
            "recipe_title": recipe["title"] if recipe else None,
            "nutrition_status": ((recipe or {}).get("nutrition") or {}).get("status"),
            "user": user,
            "sections": sections,
            "values": values,
            "errors": errors or {},
            "warnings": warnings or {},
            "came_from": came_from,
            "has_photo": has_photo,
            "is_draft": is_draft,
            "photo_days": request.app.state.photo_days,
        },
        status_code=status_code,
    )


@router.get("/recipes/{recipe_id}/edit", response_class=HTMLResponse)
def edit_form(
    request: Request, recipe_id: str, conn: DbConn, user: CurrentUser, new: str | None = None
) -> HTMLResponse:
    """The edit form for a recipe, filled in; only its owner may open it.

    `?new=photo` and `?new=text` are how a new draft arrives: the form says what it was
    made from.
    """
    recipe = owned_recipe(conn, recipe_id, user)
    values = recipe_edit.recipe_to_form(recipe)
    cleaned, _ = recipe_edit.parse_form(values)
    return edit_page(
        request,
        recipe,
        user,
        section_choices(request, recipe["meal_type"]),
        values,
        warnings=recipe_edit.warnings_for(cleaned),
        came_from=new,
        has_photo=webapp_db.get_photo_file(conn, recipe_id, user["id"]) is not None,
        is_draft=webapp_db.is_unsaved_draft(conn, recipe_id, user["id"]),
    )


@router.post("/recipes/{recipe_id}/edit")
async def save_edit(request: Request, recipe_id: str, conn: DbConn, user: CurrentUser) -> Response:
    """Check and save an edited recipe; only its owner may.

    A missing title or ingredient shows the form again with what to fix (status 422), and
    nothing is saved. Anything else is saved and the recipe page opens with a "Saved." note,
    which also lists anything that looks off (no steps, a title like a page header).
    """
    recipe = owned_recipe(conn, recipe_id, user)
    typed = await typed_fields(request)
    if typed["meal_type"] not in section_choices(request, recipe["meal_type"]):
        typed["meal_type"] = recipe["meal_type"]  # not one of the categories: keep the old one
    cleaned, errors = recipe_edit.parse_form(typed)
    if errors:
        return edit_page(
            request,
            recipe,
            user,
            section_choices(request, recipe["meal_type"]),
            typed,
            errors=errors,
            status_code=422,
            has_photo=webapp_db.get_photo_file(conn, recipe_id, user["id"]) is not None,
            is_draft=webapp_db.is_unsaved_draft(conn, recipe_id, user["id"]),
        )

    edited = recipe_edit.apply_edit(recipe, cleaned)
    webapp_db.update_recipe(conn, recipe_id, user["id"], edited)
    return redirect(f"/recipes/{recipe_id}?saved=1")


def remove_photo(request: Request, photo_file: str | None) -> None:
    """Delete an uploaded photo's file, if there is one."""
    if photo_file:
        (request.app.state.upload_dir / Path(photo_file).name).unlink(missing_ok=True)


@router.post("/recipes/{recipe_id}/discard")
def discard_draft(request: Request, recipe_id: str, conn: DbConn, user: CurrentUser) -> Response:
    """Cancel on a new draft: throw away the recipe and its photo if it was never saved;
    only its owner may. A recipe that was saved is kept, and its page opens."""
    owned_recipe(conn, recipe_id, user)
    if not webapp_db.is_unsaved_draft(conn, recipe_id, user["id"]):
        return redirect(f"/recipes/{recipe_id}")
    _, photo_file = webapp_db.delete_recipe(conn, recipe_id, user["id"])
    remove_photo(request, photo_file)
    return redirect("/recipes")


@router.get("/recipes/{recipe_id}/delete", response_class=HTMLResponse)
def delete_form(request: Request, recipe_id: str, conn: DbConn, user: CurrentUser) -> HTMLResponse:
    """The page that asks whether to delete a recipe for good; only its owner may open it."""
    recipe = owned_recipe(conn, recipe_id, user)
    return templates.TemplateResponse(
        request,
        "delete_template.html",
        {"user": user, "recipe_id": recipe_id, "recipe_title": recipe["title"]},
    )


@router.post("/recipes/{recipe_id}/delete")
def delete_recipe(request: Request, recipe_id: str, conn: DbConn, user: CurrentUser) -> Response:
    """Delete a recipe for good, with everyone's ratings of it; only its owner may."""
    owned_recipe(conn, recipe_id, user)
    deleted, photo_file = webapp_db.delete_recipe(conn, recipe_id, user["id"])
    if deleted:
        remove_photo(request, photo_file)
    return redirect("/recipes")


def merge_page(
    request: Request,
    conn: webapp_db.Connection,
    user: webapp_db.Row,
    recipe: dict,
    other: dict | None,
    chosen: dict[str, str] | None = None,
    ingredient_picks: list[str] | None = None,
    errors: dict[str, str] | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    """The merge page: the list of the user's other recipes, or, when `other` is given, the
    two recipes side by side with the picks made so far (the defaults when there are none)."""
    context: dict = {
        "user": user,
        "recipe_id": recipe["id"],
        "recipe_title": recipe["title"],
        "other": other,
        "errors": errors or {},
    }
    if other is None:
        candidates = webapp_db.list_owned_recipes(conn, user["id"], leave_out=recipe["id"])
        candidates.sort(
            key=lambda row: (
                -SequenceMatcher(None, row["title"].lower(), recipe["title"].lower()).ratio()
            )
        )
        context["candidates"] = candidates
    else:
        rows = recipe_merge.field_rows(recipe, other)
        ingredients = recipe_merge.ingredient_rows(recipe, other)
        context.update(
            other_title=other["title"],
            fields=rows,
            ingredients=ingredients,
            picked=chosen or {row["name"]: row["default"] for row in rows},
            ingredient_picked=ingredient_picks or [row["default"] for row in ingredients],
        )
    return templates.TemplateResponse(
        request, "merge_template.html", context, status_code=status_code
    )


@router.get("/recipes/{recipe_id}/merge", response_class=HTMLResponse)
def merge_form(
    request: Request, recipe_id: str, conn: DbConn, user: CurrentUser, other: str | None = None
) -> HTMLResponse:
    """Merge another of the user's recipes into this one, with the two side by side.

    Without `?other=` the page lists the user's other recipes, the likeliest copies first.
    With it, the page shows both recipes and the person picks what the merged one says.
    """
    recipe = owned_recipe(conn, recipe_id, user)
    chosen = owned_recipe(conn, other, user) if other and other != recipe_id else None
    return merge_page(request, conn, user, recipe, chosen)


@router.post("/recipes/{recipe_id}/merge")
async def merge_recipe(
    request: Request, recipe_id: str, conn: DbConn, user: CurrentUser
) -> Response:
    """Save the merged recipe the person built from two, then delete the other; the owner of
    both only.

    The picks are checked like an edit: a merged recipe with no title or no ingredient shows
    the page again (status 422) with the picks kept.
    """
    recipe = owned_recipe(conn, recipe_id, user)
    fields = {
        name: values[0]
        for name, values in parse_qs(
            (await request.body()).decode("utf-8", errors="replace"), keep_blank_values=True
        ).items()
    }
    other_id = fields.get("other", "")
    other = owned_recipe(conn, other_id, user)
    if other_id == recipe_id:
        raise HTTPException(status_code=400, detail="Pick a different recipe to merge")

    chosen, ingredient_picks = recipe_merge.picks_from(fields, recipe, other)
    values = recipe_merge.merged_form(recipe, other, chosen, ingredient_picks)
    if values["meal_type"] not in section_choices(request, recipe["meal_type"]):
        values["meal_type"] = recipe["meal_type"]
    cleaned, errors = recipe_edit.parse_form(values)
    if errors:
        return merge_page(request, conn, user, recipe, other, chosen, ingredient_picks, errors, 422)
    merged = recipe_merge.with_sources(recipe_edit.apply_edit(recipe, cleaned), other)
    _, spare_photo = webapp_db.merge_recipes(conn, recipe_id, other_id, user["id"], merged)
    remove_photo(request, spare_photo)
    return redirect(f"/recipes/{recipe_id}?merged=1")


STILL_READING = "Your last photo is still being read. Wait for it to finish first."
LINE_FULL = (
    "Several photos are being read right now, so yours wasn't added. Please try again in a minute."
)
READING_TIMED_OUT = "Uploading the photo timed out. Please try again."


def photo_upload_on(request: Request) -> None:
    """Stop here when `photo_upload: false` in config.yaml turns adding photos off.

    Raises:
        HTTPException: 404 when it is off.
    """
    if not request.app.state.photo_upload:
        raise HTTPException(status_code=404, detail="Adding photos is turned off")


def upload_page(
    request: Request,
    conn: webapp_db.Connection,
    user: webapp_db.Row,
    problem: str | None = None,
    section: str = DEFAULT_SECTION,
    status_code: int = 200,
) -> HTMLResponse:
    """The page for adding a recipe from a photo, with what went wrong if something did."""
    sections = request.app.state.categories
    return templates.TemplateResponse(
        request,
        "upload_template.html",
        {
            "user": user,
            "sections": sections,
            "section": section,
            "problem": problem,
            "photo_days": request.app.state.photo_days,
        },
        status_code=status_code,
    )


@router.get("/upload", response_class=HTMLResponse, dependencies=[Depends(photo_upload_on)])
def upload_form(request: Request, conn: DbConn, user: CurrentUser) -> HTMLResponse:
    """The page for adding a recipe from a photo."""
    return upload_page(request, conn, user)


@router.post("/upload", dependencies=[Depends(photo_upload_on)])
async def upload_photo(request: Request, conn: DbConn, user: CurrentUser) -> Response:
    """Read the photo of a recipe, or of its two pages, into a private draft and open it in the
    edit form.

    One recipe is read at a time (photo_queue.py), and this waits for its turn. When nothing
    was saved, the upload page comes back with a plain message and the chosen section kept:
    400 for a photo that can't be used, 429 when this person already has one in the line, 503
    when the line is full or reading took too long.
    """
    form = await request.form()  # a large file goes to disk, not memory, while it waits
    first, second = form.get("photo"), form.get("photo2")
    section = chosen_section(request, form.get("section"))
    photos = [first] if isinstance(first, UploadFile) else []
    if photos and isinstance(second, UploadFile) and second.filename:
        photos.append(second)
    queue: photo_queue.PhotoQueue = request.app.state.photo_queue
    try:
        recipe_photo.check_upload([(photo.size or 0, await photo.read(16)) for photo in photos])
        for photo in photos:
            await photo.seek(0)
        second_page = recipe_photo.HELPER_SECONDS * (len(photos) - 1)
        async with queue.turn(user["id"], longer_reading=second_page):
            page = await run_in_threadpool(
                recipe_photo.read_photos,
                [await photo.read() for photo in photos],
                request.app.state.tesseract_cmd,
            )
        recipe = recipe_photo.draft_from_text(page.text, section, user["name"], page.title)
    except recipe_photo.PhotoError as error:
        return upload_page(request, conn, user, str(error), section, 400)
    except photo_queue.AlreadyInLineError:
        logger.warning("User %s already has a photo in the line", user["id"])
        return upload_page(request, conn, user, STILL_READING, section, 429)
    except photo_queue.LineFullError:
        logger.warning("The photo line was full for user %s", user["id"])
        response = upload_page(request, conn, user, LINE_FULL, section, 503)
        response.headers["Retry-After"] = "30"
        return response
    except recipe_photo.PhotoTimeoutError:
        logger.warning("Reading a photo timed out for user %s", user["id"])
        return upload_page(request, conn, user, READING_TIMED_OUT, section, 503)

    upload_dir: Path = request.app.state.upload_dir
    upload_dir.mkdir(parents=True, exist_ok=True)
    photo_file = f"{recipe['id']}.jpg"
    (upload_dir / photo_file).write_bytes(page.jpeg)
    webapp_db.create_recipe(conn, recipe, user["id"], photo_file)
    return redirect(f"/recipes/{recipe['id']}/edit?new=photo")


@router.get("/recipes/{recipe_id}/photo")
def recipe_photo_file(
    request: Request, recipe_id: str, conn: DbConn, user: CurrentUser
) -> Response:
    """The photo a recipe was read from; only its owner may see it.

    Raises:
        HTTPException: 404 when the recipe has no photo or it isn't this user's.
    """
    name = webapp_db.get_photo_file(conn, recipe_id, user["id"])
    path = request.app.state.upload_dir / Path(name).name if name else None
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="Photo not found")
    return FileResponse(path, media_type=recipe_photo.MEDIA_TYPES.get(path.suffix, "image/jpeg"))


@router.post("/recipes/{recipe_id}/photo/delete")
def delete_photo(request: Request, recipe_id: str, conn: DbConn, user: CurrentUser) -> Response:
    """Delete the photo a recipe was read from and keep the recipe; only its owner may."""
    owned_recipe(conn, recipe_id, user)
    remove_photo(request, webapp_db.forget_photo(conn, recipe_id, user["id"]))
    return redirect(f"/recipes/{recipe_id}?photo_deleted=1")


@router.get("/recipes/{recipe_id}/json")
def download_json(recipe_id: str, conn: DbConn, user: CurrentUser) -> Response:
    """The recipe as a JSON file, as it is stored; only its owner may download it, because it
    names the file the recipe came from."""
    recipe = owned_recipe(conn, recipe_id, user)
    return Response(
        json.dumps(recipe, indent=2, ensure_ascii=False),
        media_type="application/json",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(recipe_id)}.json"},
    )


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
            wouldn't send, or one this user can't choose (Recommended from anyone but the
            contributor).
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


def ask_to_sign_in(request: Request, _exc: Exception) -> Response:
    """Answer a request with no sign-in.

    With Cognito it is a 401, which the request limits count: a page with a sign-in link for a
    browser, JSON otherwise. The stand-in redirects to its login page.
    """
    if request.app.state.auth_mode != auth.COGNITO_MODE:
        return redirect("/login")
    if "text/html" not in request.headers.get("accept", ""):
        return JSONResponse({"detail": "Not signed in"}, status_code=401)
    return sign_in_page(
        request,
        "Please sign in",
        message="You need to sign in to see this page.",
        show_sign_in=True,
        status_code=401,
    )


def create_app(
    config: dict[str, Any] | None = None,
    db_path: Path | None = None,
    env: Mapping[str, str] | None = None,
    *,
    post_form: cognito_auth.PostForm | None = None,
    signing_key: cognito_auth.SigningKey | None = None,
    clock: Callable[[], float] | None = None,
) -> FastAPI:
    """Build the web app.

    Args:
        config: The settings; loaded from the config file when None.
        db_path: The database file; `paths.webapp_db` from the config when None.
        env: Where the Cognito settings are read from; the process environment when None.
        post_form, signing_key: Replace the calls to Cognito; for tests only.
        clock: The time in seconds for the request limits; for tests only.

    Returns:
        The FastAPI app. Starting it creates the database schema but imports no recipes. It
        raises ConfigError when `auth.mode` is missing, or is `dev` on a server, and
        cognito_auth.SettingsError when `auth.mode` is `cognito` and a setting is missing or
        unsafe, so it never runs without a sign-in that suits where it is.
    """

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        app_config = config if config is not None else load_config(DEFAULT_CONFIG_PATH)
        configure_logging_from_config(app_config)
        environment = env if env is not None else os.environ
        mode = auth.sign_in_mode(app_config, environment)
        application.state.auth_mode = mode
        if mode == auth.COGNITO_MODE:
            signin_routes.start(application, app_config, environment, clock)
            application.include_router(
                signin_routes.cognito_router(
                    sign_in_page, "/recipes", post_form=post_form, signing_key=signing_key
                )
            )
        else:
            application.state.secret = auth.new_secret()
            application.include_router(dev_router)
        app_db_path = db_path or require_path(app_config, "webapp_db")
        application.state.db_path = app_db_path
        application.state.categories = load_categories()
        # Uploaded photos live beside the database, in the same folder the program writes to.
        application.state.upload_dir = Path(app_db_path).parent / "uploads"
        application.state.photo_upload = app_config.get("photo_upload", True) is not False
        application.state.photo_days = photo_cleanup.photo_days(app_config)
        application.state.photo_queue = photo_queue.PhotoQueue()
        application.state.tesseract_cmd = (app_config.get("paths") or {}).get("tesseract")
        # Only ensures the schema exists; recipe import is a separate, explicit step.
        conn = webapp_db.init_db(app_db_path)
        conn.close()
        async with photo_cleanup.running(
            app_db_path, application.state.upload_dir, application.state.photo_days
        ):
            yield

    application = FastAPI(
        title="Family Recipes", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    signin_routes.add_guard(application)
    application.include_router(signin_routes.public_router)
    application.include_router(router)
    application.mount("/static", StaticFiles(directory=STATIC_DIR))  # public: holds no data
    application.add_exception_handler(auth.NotSignedIn, ask_to_sign_in)
    application.add_exception_handler(StarletteHTTPException, show_error)
    return application


app = create_app()
