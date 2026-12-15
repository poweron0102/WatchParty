"""Configuração central de logs do servidor.

Os logs vão para o terminal e para um arquivo rotativo, sempre com horário.
Assim, uma falha não se perde no scrollback durante um download longo.

Variáveis de ambiente:
- ``WATCHPARTY_LOG_LEVEL``: nível do terminal (padrão ``INFO``).
- ``WATCHPARTY_LOG_FILE``: arquivo de log (padrão ``logs/watchparty.log``; vazio desativa).
- ``WATCHPARTY_LOG_FILE_LEVEL``: nível do arquivo (padrão ``DEBUG``, que inclui cada segmento).
"""
from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

FORMAT = "%(asctime)s %(levelname)-7s [%(name)s] %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def _level(name: str, default: str) -> int:
    value = (os.getenv(name) or default).strip().upper()
    level = logging.getLevelName(value)
    return level if isinstance(level, int) else logging.getLevelName(default)


def configure_logging() -> Path | None:
    console_level = _level("WATCHPARTY_LOG_LEVEL", "INFO")
    file_level = _level("WATCHPARTY_LOG_FILE_LEVEL", "DEBUG")
    formatter = logging.Formatter(FORMAT, DATE_FORMAT)

    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()

    console = logging.StreamHandler(sys.stderr)
    console.setLevel(console_level)
    console.setFormatter(formatter)
    root.addHandler(console)

    log_file = None
    raw_path = os.getenv("WATCHPARTY_LOG_FILE", "logs/watchparty.log").strip()
    if raw_path:
        log_file = Path(raw_path)
        try:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            file_handler = RotatingFileHandler(log_file, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8")
        except OSError as exc:
            log_file = None
            logging.getLogger(__name__).warning("Não foi possível abrir o arquivo de log %s: %s", raw_path, exc)
        else:
            file_handler.setLevel(file_level)
            file_handler.setFormatter(formatter)
            root.addHandler(file_handler)

    root.setLevel(min(console_level, file_level) if log_file else console_level)
    # Bibliotecas de rede registram cada requisição em INFO.
    for noisy in ("httpx", "httpcore", "asyncio", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return log_file
