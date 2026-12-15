import logging
from pathlib import Path

import pytest

from astras_recipe_app.logging_utils import configure_logging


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
