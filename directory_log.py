"""Configure directory diagnostics without changing machine-readable startup output."""
import logging
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path


log = logging.getLogger("zbattle")


def configure(options, config_path):
    defaults = dict(level="info", console=True, file="", max_bytes=10485760,
                    backup_count=5, http=True, native=True, include_ip=True)
    if not isinstance(options, dict) or options.keys()-defaults.keys():
        raise ValueError("invalid logging options")
    settings = dict(defaults, **options)
    for key in ("console", "http", "native", "include_ip"):
        if type(settings[key]) is not bool:
            raise ValueError("logging."+key+" requires true or false")
    for key in ("max_bytes", "backup_count"):
        if type(settings[key]) is not int or settings[key] < 0:
            raise ValueError("logging."+key+" requires a nonnegative integer")
    levels = dict(debug=logging.DEBUG, info=logging.INFO, warn=logging.WARNING,
                  warning=logging.WARNING, error=logging.ERROR, off=logging.CRITICAL+1)
    level = settings["level"]
    if not isinstance(level, str) or level.lower() not in levels:
        raise ValueError("logging.level must be debug, info, warn, error or off")
    path = settings["file"]
    if not isinstance(path, str):
        raise ValueError("logging.file requires a path or empty string")
    log.setLevel(levels[level.lower()])
    log.propagate = False
    for handler in log.handlers[:]:
        log.removeHandler(handler)
        handler.close()
    handlers = []
    if level.lower() != "off":
        if settings["console"]:
            handlers.append(logging.StreamHandler())
        if path:
            file = Path(config_path).resolve().parent / path
            file.parent.mkdir(parents=True, exist_ok=True)
            if settings["max_bytes"] and settings["backup_count"]:
                handlers.append(RotatingFileHandler(file, maxBytes=settings["max_bytes"],
                                                    backupCount=settings["backup_count"], encoding="utf-8"))
            else:
                handlers.append(logging.FileHandler(file, encoding="utf-8"))
    formatter = logging.Formatter("%(asctime)sZ [%(levelname)s] %(message)s", "%Y-%m-%dT%H:%M:%S")
    formatter.converter = time.gmtime
    for handler in handlers or [logging.NullHandler()]:
        handler.setFormatter(formatter)
        log.addHandler(handler)
    return settings
