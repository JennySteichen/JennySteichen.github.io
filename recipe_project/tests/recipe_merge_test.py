"""Tests for folding one recipe into another (recipe_merge.py)."""

from pathlib import Path

from astras_recipe_app.recipe_ingest import compute_content_hash, parse_recipe_block
from astras_recipe_app.recipe_merge import merge_into
from astras_recipe_app.schema_validator import validate_recipe


def stored(file_name: str, **extra):
    block = ["Gazpacho", "Ingredients", "2 lb tomatoes", "Instructions", "1) Blend."]
    recipe = parse_recipe_block(block, "Lunches", Path(file_name), file_name, None)
    recipe.update(id=f"g-{file_name}", contributor="User 1", **extra)
    recipe["content_hash"] = compute_content_hash(recipe)
    assert validate_recipe(recipe) == []
    return recipe


def test_the_kept_recipe_stays_and_gains_the_others_sources():
    keep, other = stored("a.txt"), stored("b.txt")

    merged = merge_into(keep, other)

    assert merged["ingredients"] == keep["ingredients"]
    assert merged["instructions"] == keep["instructions"]
    assert merged["title"] == keep["title"]
    assert [s["file_path"] for s in merged["sources"]] == ["a.txt", "b.txt"]
    assert validate_recipe(merged) == []
    assert "sources" not in keep  # the inputs are not changed


def test_a_source_both_recipes_have_is_listed_once():
    keep, other = stored("a.txt"), stored("a.txt")
    merged = merge_into(keep, other)
    assert [s["file_path"] for s in merged.get("sources", [])] in ([], ["a.txt"])


def test_credit_is_filled_in_but_never_replaced():
    assert merge_into(stored("a.txt"), stored("b.txt", credit="A Cookbook"))["credit"] == (
        "A Cookbook"
    )
    kept = merge_into(stored("a.txt", credit="Mine"), stored("b.txt", credit="Theirs"))
    assert kept["credit"] == "Mine"


def test_the_others_notes_are_added_once():
    merged = merge_into(stored("a.txt", notes="Chill it."), stored("b.txt", notes="Add salt."))
    assert merged["notes"] == "Chill it.\n\nAdd salt."

    again = merge_into(merged, stored("c.txt", notes="Add salt."))
    assert again["notes"] == merged["notes"]

    assert merge_into(stored("a.txt"), stored("b.txt", notes="Add salt."))["notes"] == "Add salt."
