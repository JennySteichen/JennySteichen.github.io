"""
Making a draft recipe from text that has been sorted into parts (page_sorting.py).

Both ways of adding a recipe that read text, a photo (recipe_photo.py) and pasted text or a
text file (recipe_text.py), end here. A draft is private and opens in the edit form, so it
only has to be a good start: what couldn't be sorted is in the notes.
"""

from pathlib import Path
from typing import Any

from astras_recipe_app.page_sorting import PageParts
from astras_recipe_app.recipe_ingest import compute_content_hash, generate_id, parse_recipe_block
from astras_recipe_app.schema_validator import validate_recipe


def build_draft(
    page: PageParts, untitled: str, section: str, contributor: str, source: str, file_type: str
) -> dict[str, Any]:
    """A draft recipe from its sorted parts, with a new id.

    Args:
        page: The parts.
        untitled: What to call the recipe when no title was found.
        section: The section (meal type) to file the recipe under.
        contributor: The name credited, the person who added it.
        source: Where it came from, such as "photo upload".
        file_type: The kind of file that was, such as "jpg".

    Raises:
        ValueError: It doesn't fit the recipe schema, which would be a bug.
    """
    lines = [
        page.title or untitled,
        *(["Ingredients", *page.ingredients] if page.ingredients else []),
        *(["Instructions", *page.steps] if page.steps else []),
        *page.nutrition,
    ]
    recipe = parse_recipe_block(lines, section, Path(f"recipe.{file_type}"), source, None)
    recipe["servings"] = page.servings or recipe["servings"]
    recipe["time"] = {"prep_minutes": page.prep_minutes, "cook_minutes": page.cook_minutes}
    if page.notes:
        recipe["notes"] = "\n\n".join(page.notes)
    recipe["content_hash"] = compute_content_hash(recipe)
    recipe["id"] = generate_id(recipe["title"])
    recipe["contributor"] = contributor
    problems = validate_recipe(recipe)
    if problems:
        raise ValueError(f"The draft doesn't fit the schema: {problems}")
    return recipe
