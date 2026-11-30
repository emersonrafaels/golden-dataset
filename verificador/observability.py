"""Eventos estruturados de log (mesmo contrato do `atest.observability.event`).

Os providers de LLM registram eventos nomeados (tentativas, reparos de JSON, respostas
inválidas). Aqui eles vão para o loguru: no formato texto a linha mostra o nome e os
campos (`llm_fallback task=match_lpu model=...`); no JSON, os campos ficam em `extra`.
"""

from __future__ import annotations

import logging
from typing import Any

from loguru import logger


def event(name: str, level: int | str = logging.INFO, **fields: Any) -> None:
    """Registra um evento nomeado com campos estruturados.

    Args:
        name: Nome do evento (vira o início da mensagem e o campo `event`).
        level: Nível do log (constante do `logging`, ex.: `logging.WARNING`, ou o nome).
        **fields: Campos extras do evento.
    """
    level_name = logging.getLevelName(level) if isinstance(level, int) else level.upper()
    details = " ".join(f"{key}={value}" for key, value in fields.items())
    # opt(depth=1): o log aponta para quem chamou event(), não para esta função.
    # Sem args/kwargs o loguru não aplica str.format: chaves nos campos são seguras.
    logger.opt(depth=1).bind(event=name, **fields).log(level_name, f"{name} {details}".strip())
