import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
MAX_LOG_SIZE = 10 * 1024 * 1024


def configure_logging() -> logging.Logger:
    log_dir = Path.cwd() / "data" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("psa_helper_bot")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    formatter = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)
    configured_files = {
        str(getattr(handler, "baseFilename", ""))
        for handler in logger.handlers
    }

    for filename in ("bot.log", "commands.log"):
        log_path = str(log_dir / filename)
        if log_path in configured_files:
            continue
        handler = RotatingFileHandler(
            log_path,
            maxBytes=MAX_LOG_SIZE,
            backupCount=3,
            encoding="utf-8",
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)

    discord_logger = logging.getLogger("discord")
    discord_logger.setLevel(logging.INFO)
    discord_logger.propagate = False
    discord_log_path = str(log_dir / "bot.log")
    if not any(
        str(getattr(handler, "baseFilename", "")) == discord_log_path
        for handler in discord_logger.handlers
    ):
        handler = RotatingFileHandler(
            discord_log_path,
            maxBytes=MAX_LOG_SIZE,
            backupCount=3,
            encoding="utf-8",
        )
        handler.setFormatter(formatter)
        discord_logger.addHandler(handler)

    return logger