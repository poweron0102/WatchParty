from logging_setup import configure_logging

LOG_FILE = configure_logging()

import uvicorn  # noqa: E402

from config import BIND_HOST, MEDIA_SOURCES, PORT  # noqa: E402
from server_setup import socket_app  # noqa: E402
import http_routes  # noqa: F401,E402
import socket_events  # noqa: F401,E402


if __name__ == "__main__":
    print("--- Watch Party Server Iniciando ---")
    print(f"Configurações: Porta={PORT}, Origens={len(MEDIA_SOURCES.summaries)}")
    print(f"Para configurar, acesse: http://localhost:{PORT}/host")
    if LOG_FILE:
        print(f"Logs detalhados em: {LOG_FILE.resolve()}")
    uvicorn.run(socket_app, host=BIND_HOST, port=PORT, log_level="error", log_config=None)
