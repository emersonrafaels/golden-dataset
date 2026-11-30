"""Custo estimado das execuções, a partir dos tokens gravados e da tabela de preços.

Os preços ficam no TOML, por provedor e modelo (`[llm.providers.<nome>.pricing]`), em
dólares por milhão de tokens. O custo de uma execução soma, item a item e agente a
agente, os tokens de cada chamada multiplicados pelo preço do modelo que a fez (lido
do rastro `trace_by_agent`). Respostas vindas do cache não gastam tokens e não custam.
Modelo sem preço configurado não entra na soma e aparece em `unpriced_models`.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from verificador.config.settings import LlmSettings, ModelPrice

TOKENS_PER_UNIT = 1_000_000


class RunCost(BaseModel):
    """Custo estimado de uma execução (ou de um item)."""

    model_config = ConfigDict(frozen=True)

    usd: float = Field(ge=0.0, description="custo em dólares dos tokens com preço conhecido")
    brl: float | None = Field(default=None, description="em reais, se [llm] usd_brl > 0")
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    by_model: dict[str, float] = Field(default_factory=dict, description="custo (US$) por modelo")
    unpriced_models: list[str] = Field(
        default_factory=list, description="modelos usados sem preço no TOML (fora da soma)"
    )


class CostEstimator:
    """Calcula o custo das chamadas ao LLM com os preços de `[llm.providers]`."""

    def __init__(self, llm: LlmSettings) -> None:
        """Guarda a configuração do LLM (preços e cotação do dólar).

        Args:
            llm: Seção `[llm]` validada.
        """
        self._llm = llm

    def price(self, model: str) -> ModelPrice | None:
        """Preço de um modelo "provedor:modelo" (ou só o id, no provedor padrão).

        Args:
            model: Modelo como gravado no rastro.

        Returns:
            Preço por milhão de tokens, ou None se não estiver configurado.
        """
        provider, _, model_id = model.partition(":")
        if not model_id:
            provider, model_id = self._llm.default_provider, provider
        choice = self._llm.providers.get(provider.strip().lower())
        return choice.pricing.get(model_id.strip()) if choice else None

    def of_calls(self, calls: Iterable[tuple[str, int, int]]) -> RunCost:
        """Custo de uma lista de chamadas (modelo, tokens de entrada, tokens de saída).

        Args:
            calls: Chamadas ao LLM.

        Returns:
            Custo somado, com o detalhe por modelo e os modelos sem preço.
        """
        by_model: dict[str, float] = {}
        unpriced: set[str] = set()
        total_in = total_out = 0
        for model, tokens_in, tokens_out in calls:
            total_in += tokens_in
            total_out += tokens_out
            if not tokens_in and not tokens_out:
                continue  # cache: sem custo
            price = self.price(model)
            if price is None:
                unpriced.add(model)
                continue
            cost = (tokens_in * price.input + tokens_out * price.output) / TOKENS_PER_UNIT
            by_model[model] = by_model.get(model, 0.0) + cost
        usd = sum(by_model.values())
        return RunCost(
            usd=round(usd, 6),
            brl=round(usd * self._llm.usd_brl, 6) if self._llm.usd_brl > 0 else None,
            input_tokens=total_in,
            output_tokens=total_out,
            by_model={m: round(c, 6) for m, c in sorted(by_model.items())},
            unpriced_models=sorted(unpriced),
        )

    def of_rows(self, rows: Iterable[Mapping[str, Any]]) -> RunCost:
        """Custo de linhas de resultado, pelo rastro de cada agente (`trace_by_agent`).

        Args:
            rows: Linhas do resultado (dicionários com a coluna `trace_by_agent`).

        Returns:
            Custo somado da execução.
        """
        return self.of_calls(call for row in rows for call in _calls(row.get("trace_by_agent")))


def _calls(raw: Any) -> list[tuple[str, int, int]]:
    """Chamadas ao LLM registradas no rastro de um item.

    Args:
        raw: JSON (texto) ou dicionário agente -> rastro da decisão.

    Returns:
        (modelo, tokens de entrada, tokens de saída) de cada agente que chamou o LLM.
    """
    if not raw:
        return []
    try:
        traces = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    calls = []
    for trace in traces.values() if isinstance(traces, dict) else []:
        if isinstance(trace, dict) and trace.get("model"):
            calls.append(
                (
                    str(trace["model"]),
                    int(trace.get("input_tokens") or 0),
                    int(trace.get("output_tokens") or 0),
                )
            )
    return calls
