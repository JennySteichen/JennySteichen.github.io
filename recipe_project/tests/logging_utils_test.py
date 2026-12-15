import logging
from pathlib import Path

import pytest

from astras_recipe_app.logging_utils import configure_logging, configure_logging_from_config


def test_configure_logging_writes_once_to_console_and_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root_logger = logging.getLogger()
    original_handlers = root_logger.handlers[:]
    original_level = root_logger.level
    for handler in original_handlers:
        root_logger.removeHandler(handler)

    try:
        log_file = tmp_path / "logs" / "recipe_project.log"
        configure_logging(log_file=log_file)
        configure_logging(log_file=log_file)
        logging.getLogger("logging_utils_test").info("ingest started")

        console_output = capsys.readouterr().err
        file_output = log_file.read_text(encoding="utf-8")
        assert console_output.count("ingest started") == 1
        assert file_output.count("ingest started") == 1
        assert "INFO" in console_output
        assert "INFO" in file_output
    finally:
        for handler in root_logger.handlers[:]:
            root_logger.removeHandler(handler)
            if handler not in original_handlers:
                handler.close()
        for handler in original_handlers:
            root_logger.addHandler(handler)
        root_logger.setLevel(original_level)


def test_configure_logging_rejects_unknown_level(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Invalid logging level"):
        configure_logging("verbose", tmp_path / "recipe_project.log")


def _clean_root_logger():
    root_logger = logging.getLogger()
    saved = (root_logger.handlers[:], root_logger.level)
    for handler in saved[0]:
        root_logger.removeHandler(handler)
    return root_logger, saved


def _restore_root_logger(root_logger, saved):
    for handler in root_logger.handlers[:]:
        root_logger.removeHandler(handler)
        if handler not in saved[0]:
            handler.close()
    for handler in saved[0]:
        root_logger.addHandler(handler)
    root_logger.setLevel(saved[1])


def test_without_a_log_file_only_the_console_is_used(tmp_path: Path) -> None:
    root_logger, saved = _clean_root_logger()
    try:
        assert configure_logging() is None
        assert [type(h).__name__ for h in root_logger.handlers] == ["StreamHandler"]
    finally:
        _restore_root_logger(root_logger, saved)


def test_logging_from_config_uses_the_configured_file_and_level(tmp_path: Path) -> None:
    root_logger, saved = _clean_root_logger()
    try:
        log_file = tmp_path / "logs" / "app.log"
        config = {"logging": {"level": "DEBUG"}, "paths": {"log_file": str(log_file)}}

        assert configure_logging_from_config(config) == log_file.resolve()
        assert root_logger.level == logging.DEBUG
        assert log_file.exists()
    finally:
        _restore_root_logger(root_logger, saved)


def test_logging_from_config_without_settings_logs_to_the_console_at_info() -> None:
    root_logger, saved = _clean_root_logger()
    try:
        assert configure_logging_from_config({}) is None
        assert root_logger.level == logging.INFO
    finally:
        _restore_root_logger(root_logger, saved)
