import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LOG_FILE = PROJECT_ROOT / "data" / "logs" / "recipe_project.log"
MAX_LOG_BYTES = 5 * 1024 * 1024
BACKUP_COUNT = 3
CONSOLE_HANDLER_NAME = "recipe_project_console"
FILE_HANDLER_NAME = "recipe_project_file"


def configure_logging(level: str = "INFO", log_file: Path | None = None) -> Path:
    """Log to the console and to a rotating file; safe to call more than once.

    Args:
        level: A logging level name such as `INFO` or `DEBUG`.
        log_file: The log file; the default log file when None.

    Returns:
        The absolute path of the log file.

    Raises:
        ValueError: `level` is not a logging level.
    """
    level_name = level.upper()
    numeric_level = getattr(logging, level_name, None)
    if not isinstance(numeric_level, int):
        raise ValueError(f"Invalid logging level: {level}")

    log_path = Path(log_file or DEFAULT_LOG_FILE).resolve()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    root_logger = logging.getLogger()
    root_logger.setLevel(numeric_level)
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    if not any(handler.get_name() == CONSOLE_HANDLER_NAME for handler in root_logger.handlers):
        console_handler = logging.StreamHandler()
        console_handler.set_name(CONSOLE_HANDLER_NAME)
        console_handler.setFormatter(formatter)
        root_logger.addHandler(console_handler)

    if not any(
        isinstance(handler, RotatingFileHandler)
        and handler.get_name() == FILE_HANDLER_NAME
        and Path(handler.baseFilename).resolve() == log_path
        for handler in root_logger.handlers
    ):
        file_handler = RotatingFileHandler(
            log_path,
            maxBytes=MAX_LOG_BYTES,
            backupCount=BACKUP_COUNT,
            encoding="utf-8",
        )
        file_handler.set_name(FILE_HANDLER_NAME)
        file_handler.setFormatter(formatter)
        root_logger.addHandler(file_handler)

    return log_path
