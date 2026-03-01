"""
Docstring for config_utils.py
"""

import yaml
from pathlib import Path

class ConfigError(Exception):
    pass





def load_config(config_path):
    config_path = Path(config_path)


    if not config_path.exists():
        raise ConfigError(f"Config file not found: {config_path}")


    with open(config_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)


    validate_config(config)
    return config



def validate_config(config):
    try:
        paths = config["paths"]
        recipe_dir = Path(paths["recipe_dir"])
        json_recipe_dir = Path(paths["json_recipe_dir"])
    except KeyError as e:
        raise ConfigError(f"Missing required config key: {e}")


    if not recipe_dir.exists():
        raise ConfigError(f"recipe_dir does not exist: {recipe_dir}")


    if not json_recipe_dir.exists():
        json_recipe_dir.mkdir(parents=True, exist_ok=True)