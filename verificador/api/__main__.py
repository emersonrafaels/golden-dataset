"""Sobe o painel web: `python -m verificador.api [--host 127.0.0.1] [--port 8000] [--reload]`."""

from __future__ import annotations

import argparse

import uvicorn
from loguru import logger

from verificador.config import load_settings
from verificador.logging_config import LoggingConfigurator


def main() -> None:
    """Lê os argumentos e inicia o uvicorn."""
    parser = argparse.ArgumentParser(description="Painel web do Golden Dataset")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true", help="recarrega ao editar o código")
    args = parser.parse_args()

    LoggingConfigurator(load_settings().logging).configure()
    logger.success(
        "Painel em http://{host}:{port}  (API em /api, docs em /docs)",
        host=args.host,
        port=args.port,
    )
    uvicorn.run(
        "verificador.api.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level="warning",
        log_config=None,  # o uvicorn usa o logging padrão, que o loguru captura
    )


if __name__ == "__main__":
    main()
