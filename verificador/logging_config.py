"""Logging com loguru: console legível (texto colorido) ou JSON por linha.

O `logging` da biblioteca padrão (uvicorn, httpx, SDKs dos provedores) é redirecionado
para o loguru, então tudo sai no mesmo formato. Os módulos do projeto usam
`from loguru import logger` e passam os campos estruturados como kwargs:

    logger.info("Item {item_id} processado", item_id=item.item_id, event="item_processed")

Os kwargs preenchem a mensagem e também viram campos do JSON (`record.extra`).
Atenção: com kwargs, o loguru formata a mensagem com `str.format`; nunca monte a
mensagem com f-string contendo texto do usuário (chaves no texto quebrariam o format).
"""

from __future__ import annotations

import inspect
import io
import logging
import sys

from loguru import logger

from verificador.config.settings import LoggingSettings

# hora | nível | mensagem; o traceback, quando houver, é anexado pelo loguru.
TEXT_FORMAT = "<green>{time:HH:mm:ss}</green> <level>{level: <8}</level> <level>{message}</level>"

# Bibliotecas que falam demais em INFO (uma linha por requisição HTTP).
NOISY_LIBRARIES = ("httpx", "httpcore", "anthropic", "openai", "urllib3", "google_genai")


class InterceptHandler(logging.Handler):
    """Encaminha registros do `logging` padrão para o loguru (receita da documentação)."""

    def emit(self, record: logging.LogRecord) -> None:
        """Reenvia o registro ao loguru, preservando nível, origem e exceção.

        Args:
            record: Registro do `logging` padrão.
        """
        try:
            level: str | int = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno
        # Sobe a pilha até sair do módulo logging, para o loguru apontar o chamador real.
        frame, depth = inspect.currentframe(), 0
        while frame:
            filename = frame.f_code.co_filename
            is_logging = filename == logging.__file__
            is_frozen = "importlib" in filename and "_bootstrap" in filename
            if depth > 0 and not (is_logging or is_frozen):
                break
            frame = frame.f_back
            depth += 1
        logger.opt(depth=depth, exception=record.exc_info).log(level, record.getMessage())


def _utf8_streams() -> None:
    """Garante UTF-8 no stdout/stderr redirecionados (no Windows o padrão é cp1252).

    Sem isso, "✓", "→" e acentos num terminal redirecionado viram erro de codificação.
    No console interativo do Windows o Python já usa UTF-8; nada muda.
    """
    for stream in (sys.stdout, sys.stderr):
        if (
            isinstance(stream, io.TextIOWrapper)
            and stream.encoding.lower().replace("-", "") != "utf8"
        ):
            stream.reconfigure(encoding="utf-8", errors="replace")


class LoggingConfigurator:
    """Aplica a configuração de logging definida no TOML (`[logging]`)."""

    def __init__(self, settings: LoggingSettings) -> None:
        """Guarda a configuração de logging.

        Args:
            settings: Nível e formato (`text` ou `json`) do logging.
        """
        self._settings = settings

    def configure(self) -> None:
        """Troca os handlers do loguru por um único no stderr e captura o `logging` padrão.

        `diagnose=False`: tracebacks sem os valores das variáveis, para não vazar
        chaves de API ou prompts nos logs.
        """
        _utf8_streams()
        level = self._settings.level.upper()
        logger.remove()
        if self._settings.format == "json":
            logger.add(sys.stderr, level=level, serialize=True, backtrace=False, diagnose=False)
        else:
            logger.add(
                sys.stderr,
                level=level,
                format=TEXT_FORMAT,
                colorize=None,  # cores só em terminal interativo
                backtrace=False,
                diagnose=False,
            )
        logging.basicConfig(handlers=[InterceptHandler()], level=0, force=True)
        for name in NOISY_LIBRARIES:
            logging.getLogger(name).setLevel(logging.WARNING)


# -- Formatação para as mensagens de log (pt-BR) ------------------------------------------


def fmt_int(value: float | None) -> str:
    """Inteiro com separador de milhar pt-BR ("20.187")."""
    return "—" if value is None else f"{round(value):,}".replace(",", ".")


def fmt_score(value: float | None) -> str:
    """Score com duas casas e vírgula ("0,95")."""
    return "—" if value is None else f"{value:.2f}".replace(".", ",")


def fmt_duration(ms: float | None) -> str:
    """Duração legível: "850 ms", "2,1 s" ou "1 min 07 s"."""
    if ms is None:
        return "—"
    if ms < 1000:
        return f"{ms:.0f} ms"
    seconds = ms / 1000
    if seconds < 60:
        return f"{seconds:.1f} s".replace(".", ",")
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes} min {rest:02d} s"
