"""
Loading config.yaml.

All configuration lives in recipe_project/config/: config.yaml (local,
gitignored; copy config.example.yaml), and the reviewed data files
grocery_sections.yaml, food_aliases.yaml and food_addendum.yaml. This module is
the one place that says where config.yaml is: the file named by the environment
variable ASTRAS_RECIPE_CONFIG when it is set, otherwise config/config.yaml in the
project folder next to src/. Scripts use DEFAULT_CONFIG_PATH, so they find it from
whatever folder they run in. Every other folder (data, logs, outputs) is a `paths`
entry in config.yaml, not a location written in the code.

Per docs/CODE_STANDARDS.md "No local paths": committed config holds no
absolute or user-specific paths. Under `paths`:
- a relative path resolves from the config file's folder (not from wherever
  the command runs), so "../data/webapp.db" always means recipe_project/data;
- "${NAME}" is replaced by an environment variable, for machine-specific
  values such as where LibreOffice is installed. Variables may also come from
  a gitignored `.env` file in recipe_project/ (see `.env.example`). A path
  whose variable isn't set is None: that tool or folder isn't configured.

Loading checks no paths and creates nothing. Each script asks for the paths it
needs with require_path() or require_dir().
"""

import json
import logging
import os
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

CONFIG_ENV_VAR = "ASTRAS_RECIPE_CONFIG"


def default_config_path() -> Path:
    """Where config.yaml is: the file named by `ASTRAS_RECIPE_CONFIG`, else the project's own.

    The project's own is `config/config.yaml` in the folder that holds `src/`. That is found
    from this file's location, which is only right when the code runs from the source folder
    (an editable install); a regular install must set the variable.
    """
    named = os.environ.get(CONFIG_ENV_VAR)
    if named:
        return Path(named).expanduser().resolve()
    project = Path(__file__).resolve().parents[2]  # src/astras_recipe_app/ -> src/ -> project
    return project / "config" / "config.yaml"


DEFAULT_CONFIG_PATH = default_config_path()
CONFIG_DIR = DEFAULT_CONFIG_PATH.parent
DEFAULT_ENV_FILE = CONFIG_DIR.parent / ".env"  # next to the config folder

_VARIABLE_RE = re.compile(r"\$\{(\w+)\}")
_CONTRIBUTOR_LINE_RE = re.compile(r"^contributor:.*$", re.MULTILINE)

logger = logging.getLogger(__name__)


class ConfigError(Exception):
    """A setting is missing or wrong, so the script cannot go on."""

    pass


def load_env_file(env_path: str | Path) -> None:
    """
    Set variables from a `NAME=value` file (blank lines and # comments
    skipped). Variables already set in the environment win.
    """
    env_path = Path(env_path)
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        os.environ.setdefault(name.strip(), value.strip().strip("\"'"))


def resolve_path(value: object, base_dir: Path) -> str | None:
    """A config path: variables filled in, relative paths made absolute from base_dir."""
    if value is None:
        return None
    if any(name not in os.environ for name in _VARIABLE_RE.findall(str(value))):
        return None
    value = _VARIABLE_RE.sub(lambda m: os.environ[m.group(1)], str(value))
    path = Path(value)
    return str(path if path.is_absolute() else (base_dir / path).resolve())


def load_config(config_path: str | Path, env_path: str | Path = DEFAULT_ENV_FILE) -> dict[str, Any]:
    """Read config.yaml and fill in its `paths`.

    Loads the `.env` file first so `${NAME}` variables resolve. Checks no paths and
    creates nothing; scripts ask for the ones they need with `require_path`.

    Args:
        config_path: The YAML file to read.
        env_path: A `NAME=value` file of machine-specific variables.

    Returns:
        The settings as a dict, with each `paths` value made absolute, or None when
        its variable is not set.

    Raises:
        ConfigError: The config file does not exist.
    """
    config_path = Path(config_path)

    if not config_path.exists():
        raise ConfigError(
            f"Config file not found: {config_path}. Set {CONFIG_ENV_VAR} to the path of your "
            "config.yaml, or pass --config."
        )

    load_env_file(env_path)
    with open(config_path, encoding="utf-8") as f:
        config = yaml.safe_load(f) or {}

    base_dir = config_path.resolve().parent
    paths = config.get("paths") or {}
    config["paths"] = {key: resolve_path(value, base_dir) for key, value in paths.items()}
    return config


def require_existing_files(*paths: Path) -> None:
    """Stop with a message naming every file in `paths` that does not exist.

    For the reviewed data files (food aliases, food addendum, grocery sections) that the program
    expects beside config.yaml: without them results change quietly, so a missing one is an error.

    Raises:
        ConfigError: One or more of the files are missing.
    """
    missing = [str(path) for path in paths if not Path(path).is_file()]
    if missing:
        raise ConfigError(
            "Missing file(s) expected beside config.yaml: " + ", ".join(missing) + ". Copy them "
            f"from the project's config/ folder, or point {CONFIG_ENV_VAR} at a config.yaml "
            "that has them beside it."
        )


def require_path(config: dict[str, Any], key: str, override: str | Path | None = None) -> Path:
    """
    The path a script needs: `override` when given, else `paths.<key>`.
    Raises ConfigError when neither is set.
    """
    value = override or config["paths"].get(key)
    if not value:
        raise ConfigError(f"paths.{key} is not configured")
    return Path(value)


def require_dir(config: dict[str, Any], key: str, override: str | Path | None = None) -> Path:
    """Like require_path(), for a folder that must already exist."""
    path = require_path(config, key, override)
    if not path.is_dir():
        raise ConfigError(f"{key} does not exist: {path}")
    return path


def save_contributor(config_path: str | Path, name: str) -> None:
    """Write `contributor: <name>` into the config file, leaving the rest of it as it is.

    A `contributor:` line is replaced; without one, the line is added at the top. The file is
    edited as text, not rewritten from parsed YAML, so its comments stay.

    Raises:
        OSError: The file cannot be read or written.
    """
    config_path = Path(config_path)
    line = f"contributor: {json.dumps(name, ensure_ascii=False)}"  # a JSON string is valid YAML
    text = config_path.read_text(encoding="utf-8")
    if _CONTRIBUTOR_LINE_RE.search(text):
        text = _CONTRIBUTOR_LINE_RE.sub(lambda _: line, text, count=1)
    else:
        text = f"{line}\n{text}"
    config_path.write_text(text, encoding="utf-8")


def require_contributor(
    config: dict[str, Any],
    ask: Callable[[str], str] = input,
    interactive: bool | None = None,
    config_path: str | Path | None = None,
) -> str:
    """
    The name credited as contributor of ingested recipes: `contributor` from
    the config. When it is missing or blank, ask at the terminal (`ask` takes
    the prompt, and `interactive` says whether anyone is there to answer;
    both are parameters so tests can supply them). The answer is saved to
    `config_path` when given, so the next run does not ask again; if the file
    cannot be written, the name is used for this run only and a warning says so.
    Raises ConfigError when it is not set and nobody can be asked.
    """
    name = str(config.get("contributor") or "").strip()
    if name:
        return name
    if interactive is None:
        interactive = sys.stdin.isatty()
    not_set = ConfigError(
        "contributor is not set: add `contributor: Your Name` to config/config.yaml"
    )
    if not interactive:
        raise not_set
    while not name:
        try:
            name = ask("What name should be listed as the contributor for these recipes? ").strip()
        except EOFError:
            raise not_set from None
    if config_path is not None:
        try:
            save_contributor(config_path, name)
            logger.info("Saved contributor %r to %s", name, config_path)
        except OSError as e:
            logger.warning(
                "Could not save the contributor to %s (%s); add it by hand.", config_path, e
            )
    return name
