import json
from datetime import date
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest

from generate_meal_plan import main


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
        "paths:\n  recipe_dir: source\n  json_recipe_dir: recipes\nlogging:\n  level: ERROR\n",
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
                "menu": {"Breakfast": ["Oat Bake"]},
                "recipes": ["Oat Bake"],
                "recipe_links": {"Oat Bake": "oat bake"},
                "grocery_sections": {"Pantry": ["rolled oat"]},
            }
        ),
        encoding="utf-8",
    )
    return manifest_path, tmp_path / "config.yaml", recipe_dir


def test_cli_exports_selected_manifest_to_odt(tmp_path, monkeypatch):
    manifest_path, config_path, _ = create_inputs(tmp_path)
    monkeypatch.setattr("generate_meal_plan.configure_logging", lambda _level: None)
    monkeypatch.setattr("generate_meal_plan.date", FixedDate)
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
    monkeypatch.setattr("generate_meal_plan.configure_logging", lambda _level: None)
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
    monkeypatch.setattr("generate_meal_plan.configure_logging", lambda _level: None)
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
    monkeypatch.setattr("generate_meal_plan.configure_logging", lambda _level: None)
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
    monkeypatch.setattr("generate_meal_plan.configure_logging", lambda _level: None)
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
