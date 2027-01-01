import json
from datetime import date
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest

from astras_recipe_app.generate_meal_plan import main


class FixedDate(date):
    """The print date, pinned so the test doesn't depend on the day it runs."""

    @classmethod
    def today(cls):
        return cls(2026, 12, 11)


def create_inputs(tmp_path, *, servings=8):
    source_dir = tmp_path / "source"
    recipe_dir = tmp_path / "recipes"
    source_dir.mkdir()
    recipe_dir.mkdir()
    (tmp_path / "config.yaml").write_text(
        "paths:\n  recipe_dir: source\n  json_recipe_dir: recipes\n  meal_plan_dir: meal_plans\n"
        "logging:\n  level: ERROR\n",
        encoding="utf-8",
    )
    (recipe_dir / "oat-bake.json").write_text(
        json.dumps(
            {
                "id": "oat-bake",
                "title": "Oat Bake",
                "servings": servings,
                "ingredients": [
                    {
                        "name": "rolled oats",
                        "normalized_name": "rolled oat",
                        "quantity": 1.5,
                        "unit": "cup",
                        "notes": None,
                    }
                ],
                "instructions": ["Mix and bake."],
            }
        ),
        encoding="utf-8",
    )
    manifest_path = tmp_path / "menu.json"
    manifest_path.write_text(
        json.dumps(
            {
                "duration_days": 4,
                "target_servings": 16,
                "menu": {"Breakfast": ["Oat Bake", "1 cup almond milk per serving"]},
                "recipes": ["Oat Bake"],
                "recipe_links": {"Oat Bake": "oat bake"},
            }
        ),
        encoding="utf-8",
    )
    return manifest_path, tmp_path / "config.yaml", recipe_dir


def test_cli_exports_selected_manifest_to_odt(tmp_path, monkeypatch):
    manifest_path, config_path, _ = create_inputs(tmp_path)
    monkeypatch.setattr(
        "astras_recipe_app.generate_meal_plan.configure_logging_from_config", lambda _config: None
    )
    monkeypatch.setattr("astras_recipe_app.generate_meal_plan.date", FixedDate)
    output = tmp_path / "4-day-meal-plan.odt"

    result = main(
        [
            "--manifest",
            str(manifest_path),
            "--config",
            str(config_path),
            "--output",
            str(output),
        ]
    )

    assert result == 0
    with ZipFile(output) as archive:
        content_xml = archive.read("content.xml").decode("utf-8")
    content = ElementTree.fromstring(content_xml)
    visible_text = " ".join(content.itertext())
    assert 'xlink:href="#oat-bake"' in content_xml  # linked by title, to the recipe's id
    assert "4-day menu · 16 servings · Printed: December 11, 2026" in visible_text
    assert "Scale factor: 2x" in visible_text
    assert "Batch Prep" not in visible_text


def test_cli_requires_explicit_override_for_missing_recipe_yield(tmp_path, monkeypatch):
    manifest_path, config_path, recipe_dir = create_inputs(tmp_path, servings=None)
    monkeypatch.setattr(
        "astras_recipe_app.generate_meal_plan.configure_logging_from_config", lambda _config: None
    )
    (recipe_dir / "oat-bake.json").write_text(
        json.dumps(
            {
                "id": "oat-bake",
                "title": "Oat Bake",
                "servings": None,
                "ingredients": [],
                "instructions": [],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(SystemExit) as error:
        main(["--manifest", str(manifest_path), "--config", str(config_path)])

    assert error.value.code == 2


def test_cli_uses_explicit_yield_override(tmp_path, monkeypatch):
    manifest_path, config_path, recipe_dir = create_inputs(tmp_path, servings=None)
    monkeypatch.setattr(
        "astras_recipe_app.generate_meal_plan.configure_logging_from_config", lambda _config: None
    )
    recipe_path = recipe_dir / "oat-bake.json"
    recipe_data = json.loads(recipe_path.read_text(encoding="utf-8"))
    recipe_data["servings"] = None
    recipe_path.write_text(json.dumps(recipe_data), encoding="utf-8")
    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest_data["serving_overrides"] = {"Oat Bake": 8}
    manifest_data["yield_override_notes"] = {"Oat Bake": "verified package recipe yield"}
    manifest_path.write_text(json.dumps(manifest_data), encoding="utf-8")
    output = tmp_path / "override.odt"

    result = main(
        [
            "--manifest",
            str(manifest_path),
            "--config",
            str(config_path),
            "--output",
            str(output),
        ]
    )

    assert result == 0
    with ZipFile(output) as archive:
        content = ElementTree.fromstring(archive.read("content.xml"))
    assert "Original: 8 servings (manifest override: verified package recipe yield)" in " ".join(
        content.itertext()
    )


def test_cli_leaves_out_a_recipe_you_already_have(tmp_path, monkeypatch):
    manifest_path, config_path, _ = create_inputs(tmp_path)
    monkeypatch.setattr(
        "astras_recipe_app.generate_meal_plan.configure_logging_from_config", lambda _config: None
    )
    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest_data["menu"] = {
        "Breakfast": ["Oat Bake (already have)", "1 cup almond milk per serving"]
    }
    manifest_data["recipe_links"] = {"Oat Bake (already have)": "Oat Bake"}
    manifest_path.write_text(json.dumps(manifest_data), encoding="utf-8")
    output = tmp_path / "have.odt"

    result = main(
        ["--manifest", str(manifest_path), "--config", str(config_path), "--output", str(output)]
    )

    assert result == 0
    with ZipFile(output) as archive:
        content_xml = archive.read("content.xml").decode("utf-8")
    visible_text = " ".join(ElementTree.fromstring(content_xml).itertext())
    assert "Oat Bake (already have)" in visible_text
    assert "Scale factor" not in visible_text  # no recipe page
    assert "rolled oat" not in visible_text  # no groceries from it
    assert "16 cups almond milk" in visible_text
    assert "#oat-bake" not in content_xml


def test_cli_does_not_overwrite_existing_output(tmp_path, monkeypatch):
    manifest_path, config_path, _ = create_inputs(tmp_path)
    monkeypatch.setattr(
        "astras_recipe_app.generate_meal_plan.configure_logging_from_config", lambda _config: None
    )
    output = tmp_path / "existing.odt"
    output.write_text("keep this file", encoding="utf-8")

    with pytest.raises(SystemExit) as error:
        main(
            [
                "--manifest",
                str(manifest_path),
                "--config",
                str(config_path),
                "--output",
                str(output),
            ]
        )

    assert error.value.code == 2
    assert output.read_text(encoding="utf-8") == "keep this file"


def run_single(tmp_path, monkeypatch, *args, servings=8):
    """Run --recipe Oat Bake; the default output goes under tmp_path."""
    tmp_path.mkdir(exist_ok=True)
    _, config_path, _ = create_inputs(tmp_path, servings=servings)
    monkeypatch.setattr(
        "astras_recipe_app.generate_meal_plan.configure_logging_from_config", lambda _config: None
    )
    monkeypatch.setattr("astras_recipe_app.generate_meal_plan.date", FixedDate)
    return main(["--recipe", "oat bake", "--config", str(config_path), *args])


def single_text(tmp_path):
    output = tmp_path / "meal_plans" / "20261211OatBake.odt"
    with ZipFile(output) as archive:
        return " ".join(ElementTree.fromstring(archive.read("content.xml")).itertext())


def test_one_recipe_prints_the_recipe_then_its_grocery_list(tmp_path, monkeypatch):
    assert run_single(tmp_path, monkeypatch, "--servings", "4") == 0

    text = single_text(tmp_path)
    assert text.startswith("Oat Bake Printed: December 11, 2026")
    assert "1. Menu" not in text
    assert "Planned: 4 servings | Scale factor: 0.5x" in text
    assert "Grocery List" in text
    assert "3/4 cup rolled oat" in text


def test_one_recipe_uses_its_own_servings_by_default(tmp_path, monkeypatch):
    assert run_single(tmp_path, monkeypatch) == 0

    assert "Planned: 8 servings | Scale factor: 1x" in single_text(tmp_path)


def test_a_recipe_without_servings_is_printed_as_written(tmp_path, monkeypatch):
    assert run_single(tmp_path, monkeypatch, servings=None) == 0

    text = single_text(tmp_path)
    assert "Amounts as written (the recipe gives no servings)" in text
    assert "1 1/2 cups rolled oat" in text


def test_a_recipe_without_servings_needs_its_yield_to_scale(tmp_path, monkeypatch):
    with pytest.raises(SystemExit):
        run_single(tmp_path / "a", monkeypatch, "--servings", "4", servings=None)

    scaled = tmp_path / "b"
    result = run_single(
        scaled, monkeypatch, "--servings", "4", "--recipe-yield", "2", servings=None
    )
    assert result == 0
    assert (
        "Original: 2 servings (manifest override: given with --recipe-yield) | "
        "Planned: 4 servings | Scale factor: 2x"
    ) in single_text(scaled)


def test_servings_options_are_only_for_one_recipe(tmp_path, monkeypatch):
    manifest_path, config_path, _ = create_inputs(tmp_path)

    with pytest.raises(SystemExit) as error:
        main(["--manifest", str(manifest_path), "--config", str(config_path), "--servings", "4"])

    assert error.value.code == 2
