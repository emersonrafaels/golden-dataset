"""Testes do custo estimado das execuções."""

from __future__ import annotations

import json

from verificador.config import AppSettings
from verificador.pricing import CostEstimator


def test_cost_uses_the_price_of_each_model(settings: AppSettings) -> None:
    estimator = CostEstimator(settings.llm)
    cost = estimator.of_calls([("anthropic:claude-sonnet-5-5", 20_187, 3_392)])
    # 20.187 × US$ 2 + 3.392 × US$ 10, por milhão de tokens
    assert round(cost.usd, 6) == 0.074294
    assert cost.by_model == {"anthropic:claude-sonnet-5-5": 0.074294}
    assert cost.unpriced_models == []


def test_unpriced_models_and_cache_hits(settings: AppSettings) -> None:
    estimator = CostEstimator(settings.llm)
    cost = estimator.of_calls(
        [("openai:modelo-sem-preco", 100, 10), ("anthropic:claude-opus-5-5", 0, 0)]
    )
    assert cost.usd == 0  # sem preço fica fora da soma; cache (0 tokens) não custa
    assert cost.unpriced_models == ["openai:modelo-sem-preco"]
    assert estimator.price("claude-opus-5-5") is not None  # sem prefixo: provedor padrão


def test_cost_of_rows_reads_the_trace_of_each_agent(settings: AppSettings) -> None:
    trace = {
        "material_banco": {
            "model": "anthropic:claude-opus-5-5",
            "input_tokens": 1_000_000,
            "output_tokens": 0,
        },
        "lpu": {"model": "anthropic:claude-opus-5-5", "input_tokens": 0, "output_tokens": 100_000},
    }
    cost = CostEstimator(settings.llm).of_rows([{"trace_by_agent": json.dumps(trace)}])
    assert cost.usd == 4.0 + 2.0
    assert (cost.input_tokens, cost.output_tokens) == (1_000_000, 100_000)


def test_cost_in_reais_when_rate_is_configured(settings: AppSettings) -> None:
    llm = settings.llm.model_copy(update={"usd_brl": 5.0})
    cost = CostEstimator(llm).of_calls([("anthropic:claude-opus-5-5", 1_000_000, 0)])
    assert cost.brl == 20.0
