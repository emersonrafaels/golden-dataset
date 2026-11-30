"""Decisor do top 1: o LLM escolhe entre os candidatos recuperados da KB.

Recebe os candidatos (recuperados da KB e avaliados pelas regras do catálogo) e
devolve `AgentResponse`. O limiar do agente é sempre aplicado aqui, fora
do modelo: um candidato com score abaixo do limiar vira NOT_FOUND, como faz o serviço
de match da arquitetura (top 1 + limiar).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from verificador.agents.base import CandidateEvaluation, CatalogMatchAgent, format_decimal
from verificador.llm import LlmClient
from verificador.models.schemas import AgentResponse, BudgetItem, DecisionTrace
from verificador.providers import ProviderError


class MatchDecision(BaseModel):
    """Saída estruturada pedida ao LLM (as descrições fazem parte das instruções)."""

    model_config = ConfigDict(extra="forbid")

    candidate_code: str | None = Field(
        description="code do candidato escolhido, exatamente como na lista; null se nenhum serve"
    )
    score: float | None = Field(
        description=(
            "confiança de 0 a 1 de que o candidato é tecnicamente equivalente; null sem candidato"
        )
    )
    justification: str = Field(
        description="explicação curta, em português, de qual atributo sustentou a decisão"
    )
    status: Literal["FOUND", "NOT_FOUND"] = Field(
        description="FOUND se escolheu um candidato; NOT_FOUND se nenhum é equivalente"
    )


class LlmDecider:
    """Decisão pelo LLM: o modelo escolhe entre os candidatos recuperados da KB.

    Guardas aplicadas fora do modelo:
    - o código escolhido precisa estar entre os candidatos recuperados (senão é ERROR:
      resposta inválida é falha técnica, não ausência de equivalência);
    - FOUND exige score; abaixo do limiar do agente vira NOT_FOUND.
    """

    def __init__(self, client: LlmClient, model: str) -> None:
        """Guarda o cliente de LLM e o modelo deste agente.

        Args:
            client: Cliente com cache e contingência.
            model: "provedor:modelo" (ex.: "anthropic:claude-opus-5-5", "stackspot:<id>").
        """
        self._client = client
        self.model = model

    def decide(
        self,
        agent: CatalogMatchAgent,
        item: BudgetItem,
        evaluations: Sequence[CandidateEvaluation],
    ) -> AgentResponse:
        """Pede ao LLM o top 1 entre os candidatos e aplica as guardas e o limiar.

        Args:
            agent: Agente que recuperou os candidatos.
            item: Item de orçamento.
            evaluations: Candidatos recuperados, na ordem da busca.

        Returns:
            FOUND, NOT_FOUND ou ERROR (resposta fora da lista de candidatos).

        Raises:
            ProviderError: Falha técnica do provedor (vira ERROR no orquestrador).
        """
        retrieved = tuple(e.reference.code for e in evaluations)
        if not evaluations:
            trace = DecisionTrace(model=self.model)
            return AgentResponse.not_found(
                f"[LLM] A busca na KB do agente {agent.display_name} não recuperou candidatos.",
                trace,
            )
        prompt = agent.build_prompt(item, evaluations)
        result = self._client.generate(
            task=f"match_{agent.name}",
            system=prompt.system,
            user=prompt.user,
            model=self.model,
            output=MatchDecision,
        )
        decision = result.obj
        trace = DecisionTrace(
            model=result.model,
            resolved_model=result.resolved_model,
            input_tokens=result.usage.input,
            output_tokens=result.usage.output,
            cached=result.cached,
            retrieved=retrieved,
            raw_score=decision.score,
        )
        tag = f"[LLM {result.model}]"

        if decision.status == "NOT_FOUND" or not decision.candidate_code:
            return AgentResponse.not_found(f"{tag} {decision.justification}".strip(), trace)

        by_code = {e.reference.code: e for e in evaluations}
        chosen = by_code.get(decision.candidate_code.strip())
        if chosen is None:
            raise ProviderError(
                f"[match_{agent.name}] o modelo escolheu '{decision.candidate_code}', que não está "
                f"entre os candidatos recuperados ({', '.join(retrieved)})"
            )
        if decision.score is None:
            raise ProviderError(f"[match_{agent.name}] o modelo devolveu FOUND sem score")
        score = min(max(float(decision.score), 0.0), 1.0)
        reference = chosen.reference
        if score < agent.threshold:
            return AgentResponse.not_found(
                f"{tag} Melhor candidato '{reference.technical_name}' com score "
                f"{format_decimal(score)} < limiar {format_decimal(agent.threshold)}. "
                f"{decision.justification}".strip(),
                trace,
            )
        justification = (
            f"{tag} {decision.justification} Score {format_decimal(score)} ≥ limiar "
            f"{format_decimal(agent.threshold)}. Referência {reference.code} ({reference.unit}), "
            f"posição {chosen.retrieval.rank} na busca da KB. {agent.reference_detail(reference)}"
        )
        return AgentResponse.found(
            candidate=reference.technical_name,
            candidate_code=reference.code,
            score=score,
            justification=justification.strip(),
            candidate_type=agent.candidate_type,
            trace=trace,
        )
