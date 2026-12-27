"""
Tests for loading config.yaml (config_utils.py).

Run from recipe_project/:  python -m pytest
"""

import os
from pathlib import Path

import pytest
import yaml

from astras_recipe_app.config_utils import (
    CONFIG_ENV_VAR,
    ConfigError,
    default_config_path,
    load_config,
    load_env_file,
    require_contributor,
    require_dir,
    require_existing_files,
    require_path,
    resolve_path,
    save_contributor,
)


def write_config(folder, paths):
    lines = ["paths:"] + [f'  {key}: "{value}"' for key, value in paths.items()]
    config_path = folder / "config.yaml"
    config_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return config_path


def test_relative_paths_resolve_from_the_config_folder(tmp_path, monkeypatch):
    code_dir = tmp_path / "project" / "code"
    code_dir.mkdir(parents=True)
    (tmp_path / "Recipes").mkdir()
    config_path = write_config(
        code_dir, {"recipe_dir": "../../Recipes", "json_recipe_dir": "../data/json"}
    )
    # Run from somewhere else: the paths must not depend on the working folder.
    monkeypatch.chdir(tmp_path)

    config = load_config(config_path, env_path=tmp_path / "no.env")

    assert Path(config["paths"]["recipe_dir"]) == (tmp_path / "Recipes").resolve()
    json_dir = Path(config["paths"]["json_recipe_dir"])
    assert json_dir == (tmp_path / "project" / "data" / "json").resolve()


def test_variables_come_from_the_env_file(tmp_path, monkeypatch):
    # Set then delete so monkeypatch removes what load_env_file sets afterwards.
    monkeypatch.setenv("RECIPE_TEST_TOOL", "placeholder")
    monkeypatch.delenv("RECIPE_TEST_TOOL")
    (tmp_path / "Recipes").mkdir()
    env_path = tmp_path / ".env"
    tool = tmp_path / "Tools" / "tool.exe"  # absolute on every operating system
    env_path.write_text(f'# tools\n\nRECIPE_TEST_TOOL="{tool}"\n', encoding="utf-8")
    config_path = write_config(
        tmp_path,
        {"recipe_dir": "Recipes", "json_recipe_dir": "json", "tool": "${RECIPE_TEST_TOOL}"},
    )

    config = load_config(config_path, env_path=env_path)

    assert Path(config["paths"]["tool"]) == tool


def test_environment_wins_over_the_env_file(tmp_path, monkeypatch):
    monkeypatch.setenv("RECIPE_TEST_TOOL", "from-environment")
    env_path = tmp_path / ".env"
    env_path.write_text("RECIPE_TEST_TOOL=from-file\n", encoding="utf-8")

    load_env_file(env_path)

    assert os.environ["RECIPE_TEST_TOOL"] == "from-environment"


def test_unset_variable_gives_none(tmp_path, monkeypatch):
    monkeypatch.delenv("RECIPE_TEST_UNSET", raising=False)
    assert resolve_path("${RECIPE_TEST_UNSET}", tmp_path) is None
    assert resolve_path(None, tmp_path) is None


def test_missing_config_file_is_an_error(tmp_path):
    with pytest.raises(ConfigError, match=f"not found.*{CONFIG_ENV_VAR}"):
        load_config(tmp_path / "missing.yaml")


def test_loading_checks_no_folders_and_creates_none(tmp_path):
    config_path = write_config(tmp_path, {"recipe_dir": "nowhere", "json_recipe_dir": "json"})

    load_config(config_path, env_path=tmp_path / "no.env")

    assert not (tmp_path / "json").exists()


def test_a_needed_folder_must_exist(tmp_path):
    config = {"paths": {"recipe_dir": str(tmp_path / "nowhere")}}

    with pytest.raises(ConfigError, match="recipe_dir does not exist"):
        require_dir(config, "recipe_dir")


@pytest.mark.parametrize("paths", [{}, {"json_recipe_dir": None}])
def test_a_needed_path_must_be_configured(paths):
    with pytest.raises(ConfigError, match="paths.json_recipe_dir is not configured"):
        require_path({"paths": paths}, "json_recipe_dir")


def test_an_override_replaces_the_configured_path(tmp_path):
    config = {"paths": {"recipe_dir": "nowhere"}}

    assert require_dir(config, "recipe_dir", str(tmp_path)) == tmp_path


def test_a_configured_contributor_is_used_without_asking():
    def refuse(prompt):
        raise AssertionError("should not ask")

    assert (
        require_contributor({"contributor": "  User 1 "}, ask=refuse, interactive=True) == "User 1"
    )


def test_a_missing_contributor_is_asked_for():
    prompts = []

    def ask(prompt):
        prompts.append(prompt)
        return "User 2"

    assert require_contributor({}, ask=ask, interactive=True) == "User 2"
    assert "contributor" in prompts[0]


def test_a_blank_answer_is_asked_again():
    answers = iter(["", "  ", "User 3"])

    assert (
        require_contributor({"contributor": ""}, ask=lambda _: next(answers), interactive=True)
        == "User 3"
    )


def test_a_missing_contributor_is_an_error_when_nobody_can_answer():
    with pytest.raises(ConfigError, match="contributor"):
        require_contributor({}, interactive=False)


def test_closing_input_while_asked_is_an_error():
    def closed(prompt):
        raise EOFError

    with pytest.raises(ConfigError, match="contributor"):
        require_contributor({}, ask=closed, interactive=True)


def test_an_asked_contributor_is_saved_and_not_asked_again(tmp_path):
    config_file = tmp_path / "config.yaml"
    config_file.write_text("# my settings\npaths:\n  recipe_dir: recipes\n", encoding="utf-8")

    first = require_contributor(
        {}, ask=lambda _: "User 2", interactive=True, config_path=config_file
    )

    def refuse(prompt):
        raise AssertionError("should not ask again")

    saved = yaml.safe_load(config_file.read_text(encoding="utf-8"))
    second = require_contributor(saved, ask=refuse, interactive=True, config_path=config_file)
    assert (first, second) == ("User 2", "User 2")
    assert "# my settings" in config_file.read_text(encoding="utf-8")
    assert saved["paths"] == {"recipe_dir": "recipes"}


def test_a_blank_contributor_line_is_replaced_not_repeated(tmp_path):
    config_file = tmp_path / "config.yaml"
    config_file.write_text('# who\ncontributor: ""\npaths: {}\n', encoding="utf-8")

    save_contributor(config_file, 'User "Q" Ó')

    text = config_file.read_text(encoding="utf-8")
    assert text.count("contributor:") == 1
    assert text.startswith("# who\n")
    assert yaml.safe_load(text)["contributor"] == 'User "Q" Ó'


def test_a_name_that_cannot_be_saved_is_still_used(tmp_path, caplog):
    missing = tmp_path / "nowhere" / "config.yaml"

    name = require_contributor({}, ask=lambda _: "User 3", interactive=True, config_path=missing)

    assert name == "User 3"
    assert "Could not save the contributor" in caplog.text


def test_the_config_location_comes_from_the_environment_variable(tmp_path, monkeypatch):
    named = tmp_path / "elsewhere" / "my_config.yaml"
    monkeypatch.setenv(CONFIG_ENV_VAR, str(named))

    assert default_config_path() == named.resolve()


def test_the_config_location_defaults_to_the_projects_own_config(monkeypatch):
    monkeypatch.delenv(CONFIG_ENV_VAR, raising=False)

    default = default_config_path()

    assert default.parts[-2:] == ("config", "config.yaml")
    assert (default.parent.parent / "src" / "astras_recipe_app").is_dir()


def test_required_files_that_exist_pass(tmp_path):
    present = tmp_path / "food_aliases.yaml"
    present.write_text("{}", encoding="utf-8")

    require_existing_files(present)


def test_every_missing_required_file_is_named(tmp_path):
    present = tmp_path / "food_aliases.yaml"
    present.write_text("{}", encoding="utf-8")

    with pytest.raises(ConfigError) as caught:
        require_existing_files(present, tmp_path / "food_addendum.yaml", tmp_path / "other.yaml")

    message = str(caught.value)
    assert "food_addendum.yaml" in message
    assert "other.yaml" in message
    assert "food_aliases.yaml" not in message
    assert CONFIG_ENV_VAR in message
