"""Provedor e decisor determinísticos usados só pelos testes, no lugar do LLM.

Os agentes por tarefa chamam o `ScriptedProvider`, registrado como provedor "test".

O ambiente `test` configura `[llm] model = "test:regras"`. A fixture `no_paid_llm`
(conftest) intercepta o `LlmDecider` desses modelos e decide pelas regras do catálogo,
sem rede e sem custo, de forma reproduzível. Modelos de outros provedores (como o
"fake:" de `test_llm.py`) seguem o caminho real do `LlmDecider`.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from verificador.agents.base import CandidateEvaluation, CatalogMatchAgent, format_decimal
from verificador.models.schemas import AgentResponse, BudgetItem, DecisionTrace
from verificador.providers import Provider, ProviderResponse, Request, Usage
from verificador.providers.base import T

TEST_PROVIDER = "test"


class ScriptedProvider(Provider):
    """Provedor sem rede: `reply` recebe a requisição e o schema e devolve a resposta.

    Guarda as requisições em `requests`, para conferir o que o modelo viu.
    """

    name = TEST_PROVIDER

    def __init__(self, reply: Callable[[Request, dict[str, Any]], dict[str, Any]] | None = None):
        self.reply = reply or first_option
        self.requests: list[Request] = []

    def generate(self, req: Request, output: type[T]) -> ProviderResponse[T]:
        self.requests.append(req)
        reply = self.reply(req, output.model_json_schema())
        return ProviderResponse(output.model_validate(reply), Usage(100, 10), req.model)


def first_option(_: Request, schema: dict[str, Any]) -> dict[str, Any]:
    """Resposta mínima válida: a primeira classe, listas vazias e textos fixos."""
    empty = {"array": [], "boolean": True}
    return {
        name: about["enum"][0] if "enum" in about else empty.get(about.get("type"), "ok")
        for name, about in schema["properties"].items()
    }


class RuleBasedDecider:
    """Top 1 das regras do catálogo, se atingir o limiar do agente.

    Não comprova equivalência técnica; existe para os testes do pipeline, da API e do
    gabarito rodarem sem chamar provedor pago.
    """

    def __init__(self, model: str) -> None:
        """Guarda o modelo de teste registrado no rastro.

        Args:
            model: "test:<nome>" configurado no ambiente de testes.
        """
        self.model = model

    def decide(
        self,
        agent: CatalogMatchAgent,
        item: BudgetItem,
        evaluations: Sequence[CandidateEvaluation],
    ) -> AgentResponse:
        """Escolhe o melhor candidato válido pelas regras e aplica o limiar.

        Args:
            agent: Agente que recuperou e avaliou os candidatos.
            item: Item de orçamento.
            evaluations: Candidatos avaliados, na ordem da busca.

        Returns:
            FOUND com o melhor candidato acima do limiar; senão, NOT_FOUND explicado.
        """
        trace = DecisionTrace(
            model=self.model, retrieved=tuple(e.reference.code for e in evaluations)
        )
        ranked = agent.ranked(evaluations)
        best = ranked[0] if ranked and ranked[0].is_valid else None
        if best is not None and best.score >= agent.threshold:
            reference = best.reference
            justification = (
                f"[MOCK] Regra de teste no agente {agent.display_name}: {best.rule}; "
                f"score {format_decimal(best.score)} ≥ limiar {format_decimal(agent.threshold)}. "
                f"Referência {reference.code} ({reference.unit}), posição "
                f"{best.retrieval.rank} na busca da KB. {agent.reference_detail(reference)}"
            )
            return AgentResponse.found(
                candidate=reference.technical_name,
                candidate_code=reference.code,
                score=best.score,
                justification=justification.strip(),
                candidate_type=agent.candidate_type,
                trace=trace,
            )
        discarded = [
            e for e in evaluations if not e.is_valid and agent.shares_terms(item, e.reference)
        ]
        return AgentResponse.not_found(self._not_found(agent, best, discarded), trace)

    @staticmethod
    def _not_found(
        agent: CatalogMatchAgent,
        best: CandidateEvaluation | None,
        discarded: Sequence[CandidateEvaluation],
    ) -> str:
        """Explica por que nenhum candidato foi aceito.

        Args:
            agent: Agente avaliado.
            best: Melhor avaliação válida (abaixo do limiar), ou None.
            discarded: Descartes de referências parecidas com o item.

        Returns:
            Justificativa do NOT_FOUND.
        """
        parts = [
            f"[MOCK] Nenhum candidato no agente {agent.display_name} acima do limiar "
            f"{format_decimal(agent.threshold)}."
        ]
        if best is not None and best.score > 0:
            parts.append(
                f"Melhor similaridade: '{best.reference.technical_name}' "
                f"({format_decimal(best.score)})."
            )
        if discarded:
            details = "; ".join(
                f"'{e.reference.technical_name}' ({e.discard_reason})" for e in discarded
            )
            parts.append(f"Descartados: {details}.")
        return " ".join(parts)


def solve(draft: dict[str, Any], sample: Sequence[str]) -> dict[str, Any]:
    """Resolve as pendências que os exemplos do Golden Lab trazem de propósito.

    Args:
        draft: Rascunho de exemplo, alterado no lugar.
        sample: Casos sorteados para a auditoria.

    Returns:
        O próprio rascunho, pronto para congelar.
    """
    places: dict[str, set[str]] = {}
    for case in draft["cases"]:
        places.setdefault(case["group_id"], set()).add(case["split"])
    for case in draft["cases"]:
        first, second = case["votes"]
        if first != second:  # nos exemplos, vale sempre o revisor A
            case.update(adjudication=first, adjudication_reason="decisão do especialista")
        if len(places[case["group_id"]]) > 1:
            case["split"] = "holdout"
        if case["id"] in sample:
            case["audit"] = True
    return draft
