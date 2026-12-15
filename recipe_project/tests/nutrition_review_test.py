"""
Tests for the nutrition review report (nutrition_review.py), against a tiny
in-memory index -- the FoodData Central files aren't needed.

Run from recipe_project/:  python -m pytest
"""

import json

import pytest

from astras_recipe_app import calculate_nutrition, nutrition_review
from astras_recipe_app.calculate_nutrition import _tokenize
from astras_recipe_app.config_utils import ConfigError
from astras_recipe_app.nutrition_review import (
    load_recipes,
    reparse_ingredients,
    report_markdown,
    review,
)


def food(fdc_id, description, calories, portions):
    return {
        "fdc_id": fdc_id,
        "description": description,
        "category_id": 20,
        "per_100g": {"calories_kcal": calories, "carbohydrates_g": 0, "protein_g": 0, "fat_g": 0},
        "portions": portions,
        "_tokens": _tokenize(description),
    }


OATS = food("1", "Oats, rolled", 380, {"cup": 80})
FLOUR_WHEAT = food("2", "Flour", 364, {"cup": 125})
FLOUR_ALMOND = food("3", "Flour, raw", 571, {"cup": 112})
CINNAMON = food("4", "Spices, cinnamon, ground", 247, {})


def make_index(aliases=None):
    foods = [OATS, FLOUR_WHEAT, FLOUR_ALMOND, CINNAMON]
    return {
        "foods": foods,
        "_by_id": {f["fdc_id"]: f for f in foods},
        "_aliases": aliases or {},
    }


def recipe(*lines, nutrition=None):
    return {
        "title": "Test",
        "servings": None,
        "ingredients": [{"raw_text": line} for line in lines],
        "nutrition": nutrition,
    }


def test_reparse_drops_debris_and_keeps_headings():
    ingredients = reparse_ingredients(recipe("Topping:", "1 cup rolled oats", "(cid:603)(cid:4)"))
    assert [ing.get("kind") for ing in ingredients] == ["heading", None]
    assert ingredients[1]["quantity"] == 1


def test_review_counts_statuses_and_reasons():
    recipes = [
        recipe("1 cup rolled oats"),  # calculated
        recipe("1 cup rolled oats", "1/2 cup flour"),  # flour is ambiguous
        recipe("1 tsp ground cinnamon", "2 cups dragonfruit"),  # cinnamon has no tsp weight
        recipe("1 cup rolled oats", nutrition={"status": "stated"}),
        recipe(),
    ]
    result = review(recipes, make_index())

    assert result["statuses"] == {
        "calculated": 1,
        "unavailable": 2,
        "stated": 1,
        "no ingredients": 1,
    }
    assert result["names"]["flour"].reasons == {"ambiguous": 1}
    assert result["names"]["dragonfruit"].examples == ["2 cups dragonfruit"]
    assert result["amounts"][("Spices, cinnamon, ground", "no USDA weight for tsp")].count == 1
    assert result["blocked_by_one"] == {"flour": 1}
    assert result["matched"][("rolled oat", "Oats, rolled", "exact")] == 2
    assert result["alias_problems"] == []


def test_review_lists_stale_aliases():
    aliases = {frozenset({"oat"}): {"name": "oat", "fdc_id": 99, "description": "Oats"}}
    result = review([], make_index(aliases))
    assert result["alias_problems"] == ["oat: fdc_id 99 is not in the index"]


def test_report_markdown_has_every_section():
    aliases = {frozenset({"oat"}): {"name": "oat", "fdc_id": 99, "description": "Oats"}}
    result = review(
        [recipe("1/2 cup flour"), recipe("1 tsp ground cinnamon"), recipe("1 cup rolled oats")],
        make_index(aliases),
    )
    report = report_markdown(result, limit=1)

    assert "Recipes: 3. unavailable: 2, calculated: 1" in report
    assert "## Alias problems" in report
    assert "| flour | 1 |" in report  # blocks a recipe alone
    assert "| flour | 1 | ambiguous | 1/2 cup flour | 2: Flour; 3: Flour, raw |" in report
    assert (
        "| Spices, cinnamon, ground | no USDA weight for tsp | 1 | 1 tsp ground cinnamon |"
        in report
    )
    assert "| rolled oat | Oats, rolled | exact | 1 |" in report


def test_report_escapes_table_cells_and_notes_hidden_names():
    result = review([recipe("2 cups dragon|fruit", "1 cup kiwano")], make_index())
    report = report_markdown(result, limit=1)
    assert "| 2 cups dragon\\|fruit |" in report  # first by name; kiwano is cut
    assert "kiwano" not in report
    assert "1 more names not shown." in report


def test_load_recipes_skips_unreadable_files(tmp_path):
    (tmp_path / "Breakfast").mkdir()
    (tmp_path / "Breakfast" / "a.json").write_text(json.dumps(recipe("1 cup rolled oats")))
    (tmp_path / "bad.json").write_text("{not json")
    assert [r["title"] for r in load_recipes(tmp_path)] == ["Test"]


def test_main_writes_the_report(tmp_path, monkeypatch):
    recipes_dir = tmp_path / "json"
    recipes_dir.mkdir()
    (recipes_dir / "a.json").write_text(json.dumps(recipe("1 cup rolled oats")))
    config = {
        "paths": {
            "json_recipe_dir": str(recipes_dir),
            "nutrition_index_cache": str(tmp_path / "cache.json"),
            "nutrition_review_file": str(tmp_path / "configured" / "review.md"),
        },
        "logging": {"level": "WARNING"},
    }
    monkeypatch.setattr(nutrition_review, "load_config", lambda path: config)
    (tmp_path / "cache.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(calculate_nutrition, "require_reviewed_food_files", lambda: None)
    monkeypatch.setattr(
        calculate_nutrition, "load_or_build_index", lambda fdc_dir, cache: make_index()
    )

    output = tmp_path / "out" / "review.md"
    result = nutrition_review.main(["--output", str(output)])

    assert result["statuses"] == {"calculated": 1}
    assert output.read_text(encoding="utf-8").startswith("# Nutrition review")


def test_main_writes_to_the_configured_report_file_by_default(tmp_path, monkeypatch):
    recipes_dir = tmp_path / "json"
    recipes_dir.mkdir()
    (recipes_dir / "a.json").write_text(json.dumps(recipe("1 cup rolled oats")))
    report = tmp_path / "configured" / "review.md"
    config = {
        "paths": {
            "json_recipe_dir": str(recipes_dir),
            "nutrition_index_cache": str(tmp_path / "cache.json"),
            "nutrition_review_file": str(report),
        },
    }
    monkeypatch.setattr(nutrition_review, "load_config", lambda path: config)
    (tmp_path / "cache.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(calculate_nutrition, "require_reviewed_food_files", lambda: None)
    monkeypatch.setattr(
        calculate_nutrition, "load_or_build_index", lambda fdc_dir, cache: make_index()
    )

    nutrition_review.main([])

    assert report.read_text(encoding="utf-8").startswith("# Nutrition review")


def test_main_without_a_nutrition_index_is_a_clear_error(tmp_path, monkeypatch):
    recipes_dir = tmp_path / "json"
    recipes_dir.mkdir()
    config = {"paths": {"json_recipe_dir": str(recipes_dir)}}
    monkeypatch.setattr(nutrition_review, "load_config", lambda path: config)

    with pytest.raises(ConfigError, match="nutrition_index_cache"):
        nutrition_review.main(["--output", str(tmp_path / "review.md")])
