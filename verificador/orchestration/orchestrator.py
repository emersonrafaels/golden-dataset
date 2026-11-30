"""Orquestração dos agentes em cascata (padrão Chain of Responsibility).

Cada `AgentHandler` envolve um agente: executa, mede a latência e, se não houver
candidato, encaminha o item ao próximo elo. O primeiro FOUND encerra o fluxo. Uma
falha técnica (exceção ou resposta ERROR) também encerra o fluxo como ERROR: ela
nunca é convertida em NOT_FOUND, porque um erro no primeiro agente não prova que o
item não pertence àquele catálogo.
"""

from __future__ import annotations

import time
from collections.abc import Sequence

from loguru import logger

from verificador.agents.base import MatchAgent
from verificador.logging_config import fmt_duration, fmt_int, fmt_score
from verificador.models.schemas import (
    AgentExecution,
    AgentResponse,
    BudgetItem,
    MatchStatus,
    OrchestrationResult,
)

NO_AGENT_FOUND_MESSAGE = (
    "Nenhum agente encontrou candidato acima do limiar; o item se mantém como Não LPU."
)


class AgentHandler:
    """Elo da corrente: executa um agente e decide se encaminha ao próximo."""

    def __init__(self, agent: MatchAgent, next_handler: AgentHandler | None = None) -> None:
        """Envolve o agente e, opcionalmente, liga o próximo elo.

        Args:
            agent: Agente executado por este elo.
            next_handler: Próximo elo da corrente, chamado quando o agente devolve
                NOT_FOUND. None indica o último elo.
        """
        self._agent = agent
        self._next = next_handler

    @property
    def agent_name(self) -> str:
        """Nome do agente envolvido por este elo."""
        return self._agent.name

    @property
    def display_name(self) -> str:
        """Nome de exibição do agente (o nome técnico, se ele não tiver um)."""
        return str(getattr(self._agent, "display_name", self._agent.name))

    def set_next(self, handler: AgentHandler) -> AgentHandler:
        """Liga o próximo elo e o devolve, permitindo encadear chamadas.

        Args:
            handler: Elo chamado quando este agente devolver NOT_FOUND.

        Returns:
            O próprio `handler`.
        """
        self._next = handler
        return handler

    def handle(self, item: BudgetItem, trail: list[AgentExecution]) -> AgentResponse:
        """Processa o item; registra a execução em `trail` e encaminha se preciso.

        Args:
            item: Item de orçamento.
            trail: Lista onde cada elo acrescenta o registro da sua execução
                (modificada no lugar).

        Returns:
            Resposta do primeiro agente que devolver FOUND ou ERROR, ou a do último
            agente se todos devolverem NOT_FOUND.
        """
        response, latency_ms = self._run_agent(item)
        trail.append(
            AgentExecution(
                agent_name=self.agent_name,
                status=response.status,
                latency_ms=latency_ms,
                justification=response.justification,
                trace=response.trace,
            )
        )
        self._log_step(item, response, latency_ms)
        if response.status is MatchStatus.NOT_FOUND and self._next is not None:
            return self._next.handle(item, trail)
        return response

    def _log_step(self, item: BudgetItem, response: AgentResponse, latency_ms: float) -> None:
        """Uma linha legível por agente consultado: decisão, candidatos, LLM e tempo.

        Args:
            item: Item de orçamento.
            response: Resposta do agente.
            latency_ms: Duração da consulta ao agente.
        """
        trace = response.trace
        details = []
        if trace is not None:
            details.append(f"{len(trace.retrieved)} candidatos da KB")
            if trace.model:
                usage = (
                    "cache"
                    if trace.cached
                    else f"{fmt_int(trace.input_tokens)}→{fmt_int(trace.output_tokens)} tokens"
                )
                details.append(f"{trace.model} ({usage})")
        details.append(fmt_duration(latency_ms))
        fields = {
            "agent": self.display_name,
            "item_id": item.item_id,
            "status": response.status.value,
            "latency_ms": round(latency_ms, 1),
            "details": " · ".join(details),
            "event": "agent_executed",
        }
        if response.status is MatchStatus.FOUND:
            logger.info(
                "    {agent}: encontrou {candidate} (score {score}) · {details}",
                candidate=response.candidate,
                score=fmt_score(response.score),
                **fields,
            )
        elif response.status is MatchStatus.NOT_FOUND:
            following = f" → segue para {self._next.display_name}" if self._next else ""
            logger.info(
                "    {agent}: não encontrou{following} · {details}", following=following, **fields
            )
        else:
            logger.warning(
                "    {agent}: erro técnico, a cascata para aqui · {error} · {details}",
                error=response.justification,
                **fields,
            )

    def _run_agent(self, item: BudgetItem) -> tuple[AgentResponse, float]:
        """Chama o agente protegendo o fluxo contra exceções técnicas.

        Args:
            item: Item de orçamento.

        Returns:
            Tupla com a resposta do agente (ERROR se ele levantar exceção ou devolver
            outro tipo) e a latência da chamada em milissegundos.
        """
        start = time.perf_counter()
        try:
            response = self._agent.match(item)
            if not isinstance(response, AgentResponse):
                raise TypeError(
                    f"agente devolveu {type(response).__name__}, esperado AgentResponse"
                )
        # Captura ampla de propósito: qualquer falha do agente vira ERROR explícito.
        except Exception as exc:
            logger.opt(exception=True).error(
                "Falha técnica no agente {agent} ao processar {item_id}",
                agent=self.agent_name,
                item_id=item.item_id,
                event="agent_error",
            )
            response = AgentResponse.error(
                f"Falha técnica no agente {self.agent_name}: {type(exc).__name__}: {exc}"
            )
        return response, (time.perf_counter() - start) * 1000


class AgentOrchestrator:
    """Executa os agentes na ordem configurada e consolida o resultado do item."""

    def __init__(self, agents: Sequence[MatchAgent]) -> None:
        """Valida os agentes e monta a corrente na ordem recebida.

        Args:
            agents: Agentes na ordem da cascata.

        Raises:
            ValueError: Se a lista estiver vazia ou tiver agentes com o mesmo nome.
        """
        if not agents:
            raise ValueError("o orquestrador precisa de pelo menos um agente")
        names = [agent.name for agent in agents]
        if len(set(names)) != len(names):
            raise ValueError(f"agentes repetidos na cascata: {names}")
        self._agents = tuple(agents)
        self._head = self._build_chain(self._agents)

    @property
    def agent_order(self) -> list[str]:
        """Ordem efetiva dos agentes na cascata."""
        return [agent.name for agent in self._agents]

    @property
    def agents(self) -> tuple[MatchAgent, ...]:
        """Agentes na ordem da cascata."""
        return self._agents

    @staticmethod
    def _build_chain(agents: Sequence[MatchAgent]) -> AgentHandler:
        """Monta a corrente de handlers a partir da lista ordenada de agentes.

        Args:
            agents: Agentes na ordem da cascata (ao menos um).

        Returns:
            Primeiro elo da corrente.
        """
        head = AgentHandler(agents[0])
        current = head
        for agent in agents[1:]:
            current = current.set_next(AgentHandler(agent))
        return head

    @staticmethod
    def _not_found_summary(trail: Sequence[AgentExecution]) -> str:
        """Junta a justificativa de cada agente, útil para a curadoria do gabarito.

        Args:
            trail: Execuções dos agentes, na ordem.

        Returns:
            Mensagem padrão de NOT_FOUND seguida das justificativas de cada agente.
        """
        details = " | ".join(f"{e.agent_name}: {e.justification}" for e in trail if e.justification)
        return f"{NO_AGENT_FOUND_MESSAGE} {details}".strip()

    def run(
        self, item_name: str, item_id: str = "-", unit: str | None = None
    ) -> OrchestrationResult:
        """Recebe a descrição do item e executa o fluxo completo.

        Args:
            item_name: Descrição do item de orçamento.
            item_id: Identificador do item, usado nos logs.
            unit: Unidade do item, se houver.

        Returns:
            Resultado consolidado do fluxo para o item.

        Raises:
            pydantic.ValidationError: Se `item_name` ou `item_id` estiverem vazios.
        """
        return self.run_item(BudgetItem(item_id=item_id, item_name=item_name, unit=unit))

    def run_item(self, item: BudgetItem) -> OrchestrationResult:
        """Executa a cascata para um `BudgetItem` já validado.

        Args:
            item: Item de orçamento.

        Returns:
            Resultado com a resposta final, a trilha de execuções, a latência total
            e a mensagem de erro (quando o status for ERROR).
        """
        trail: list[AgentExecution] = []
        start = time.perf_counter()
        response = self._head.handle(item, trail)
        total_ms = (time.perf_counter() - start) * 1000

        if response.status is MatchStatus.NOT_FOUND:
            response = AgentResponse.not_found(self._not_found_summary(trail))

        error_message = response.justification if response.status is MatchStatus.ERROR else None
        result = OrchestrationResult(
            response=response,
            executions=tuple(trail),
            total_latency_ms=total_ms,
            error_message=error_message,
        )
        logger.debug(
            "Item {item_id} processado: {status} em {latency}",
            item_id=item.item_id,
            status=response.status.value,
            candidate_type=response.candidate_type.value if response.candidate_type else None,
            executed_agents=result.executed_agents,
            latency=fmt_duration(total_ms),
            event="item_processed",
        )
        return result
