"""Decisor determinístico usado só pelos testes, no lugar do LLM.

O ambiente `test` configura `[llm] model = "test:regras"`. A fixture `no_paid_llm`
(conftest) intercepta o `LlmDecider` desses modelos e decide pelas regras do catálogo,
sem rede e sem custo, de forma reproduzível. Modelos de outros provedores (como o
"fake:" de `test_llm.py`) seguem o caminho real do `LlmDecider`.
"""

from __future__ import annotations

from collections.abc import Sequence

from verificador.agents.base import CandidateEvaluation, CatalogMatchAgent, format_decimal
from verificador.models.schemas import AgentResponse, BudgetItem, DecisionTrace

TEST_PROVIDER = "test"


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
