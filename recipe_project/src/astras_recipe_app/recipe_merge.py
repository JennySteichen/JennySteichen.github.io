"""
Folding one recipe into another when someone contributed the same recipe twice.

The recipe that is kept stays as it is: its title, ingredients and steps are not combined
with the other's, because blending two versions silently would produce a recipe nobody
wrote. What moves over is what would otherwise be lost: where the other came from (its source
files and credit) and anything its contributor wrote in its notes. The contributor then fixes
the wording in the normal edit form.

Works on plain dicts, so it is tested without the web app. Ratings, sharing and photos live
in the database and are handled there (webapp_db.merge_recipes).
"""

import copy
from typing import Any

from astras_recipe_app.recipe_ingest import compute_content_hash
from astras_recipe_app.schema_validator import validate_recipe


def _source_refs(recipe: dict[str, Any]) -> list[dict[str, Any]]:
    """Every source file the recipe is known from, its own `source` first."""
    refs = list(recipe.get("sources") or [])
    if recipe.get("source"):
        refs.insert(0, recipe["source"])
    return refs


def merge_into(keep: dict[str, Any], other: dict[str, Any]) -> dict[str, Any]:
    """The kept recipe with the other's sources, credit and notes added.

    Raises:
        ValueError: The result doesn't fit the recipe schema (a bug, not a user mistake).
    """
    merged = copy.deepcopy(keep)

    sources: list[dict[str, Any]] = []
    seen: set[str] = set()
    for ref in [*_source_refs(keep), *_source_refs(other)]:
        if ref["file_path"] not in seen:
            seen.add(ref["file_path"])
            sources.append(ref)
    if len(sources) > 1 or "sources" in merged:
        merged["sources"] = sources

    if not merged.get("credit") and other.get("credit"):
        merged["credit"] = other["credit"]

    other_notes = (other.get("notes") or "").strip()
    kept_notes = (merged.get("notes") or "").strip()
    if other_notes and other_notes not in kept_notes:
        merged["notes"] = f"{kept_notes}\n\n{other_notes}" if kept_notes else other_notes

    merged["content_hash"] = compute_content_hash(merged)
    problems = validate_recipe(merged)
    if problems:
        raise ValueError(f"The merged recipe is invalid: {problems}")
    return merged
