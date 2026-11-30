"""Testes da cascata de agentes (Chain of Responsibility)."""

from __future__ import annotations

import pytest

from tests.conftest import StubAgent, always_fails, always_found, never_found
from verificador.agents import AgentFactory
from verificador.models.schemas import AgentResponse, CandidateType, MatchStatus
from verificador.orchestration import AgentOrchestrator


class TestCascadeWithMocks:
    """Fluxo com os três mocks reais."""

    def test_nlpu_called_when_material_banco_finds_nothing(
        self, orchestrator: AgentOrchestrator
    ) -> None:
        """(2) Sem candidato no Material Banco, o NLPU Pricing é chamado."""
        result = orchestrator.run("Luminária de embutir LED 60x60", unit="UN")
        assert result.executed_agents == ["material_banco", "nlpu_pricing"]
        assert result.response.candidate_type is CandidateType.NLPU_PRICING

    def test_lpu_called_when_first_two_find_nothing(self, orchestrator: AgentOrchestrator) -> None:
        """(3) Sem candidato nos dois primeiros, a LPU é chamada."""
        result = orchestrator.run("Ponto de lógica", unit="PT")
        assert result.executed_agents == ["material_banco", "nlpu_pricing", "lpu"]
        assert result.response.candidate_type is CandidateType.LPU

    def test_not_found_when_no_agent_finds(self, orchestrator: AgentOrchestrator) -> None:
        """(5) Nenhum candidato em nenhum agente -> NOT_FOUND."""
        result = orchestrator.run("Taxa de mobilização especial", unit="VB")
        assert result.response.status is MatchStatus.NOT_FOUND
        assert result.response.candidate is None
        assert result.response.score is None
        assert result.error_message is None
        assert len(result.executions) == 3

    def test_order_is_configurable(self, factory: AgentFactory) -> None:
        """O item existe no NLPU Pricing e na LPU: a ordem decide quem responde."""
        reversed_order = AgentOrchestrator(factory.create_chain(["lpu", "nlpu_pricing"]))
        result = reversed_order.run('Eletroduto PVC 3/4"', unit="M")
        assert reversed_order.agent_order == ["lpu", "nlpu_pricing"]
        assert result.response.candidate_type is CandidateType.LPU
        assert result.executed_agents == ["lpu"]

    def test_latency_is_measured(self, orchestrator: AgentOrchestrator) -> None:
        result = orchestrator.run("Ponto de lógica", unit="PT")
        assert result.total_latency_ms > 0
        assert set(result.latency_by_agent) == {"material_banco", "nlpu_pricing", "lpu"}
        assert sum(e.latency_ms for e in result.executions) <= result.total_latency_ms


class TestCascadeWithStubs:
    """Fluxo isolado dos catálogos, com agentes falsos."""

    def test_stops_at_first_found(self) -> None:
        """(4) O primeiro FOUND encerra a execução."""
        first = StubAgent("a1", never_found)
        second = StubAgent("a2", always_found(CandidateType.NLPU_PRICING))
        third = StubAgent("a3", always_found(CandidateType.LPU))
        result = AgentOrchestrator([first, second, third]).run("item", item_id="I-1")

        assert result.response.candidate_type is CandidateType.NLPU_PRICING
        assert result.executed_agents == ["a1", "a2"]
        assert third.calls == []

    def test_exception_is_recorded_as_error(self) -> None:
        """(6) Exceção técnica vira ERROR, não NOT_FOUND, e encerra a cascata."""
        failing = StubAgent("a1", always_fails)
        never_called = StubAgent("a2", always_found(CandidateType.LPU))
        result = AgentOrchestrator([failing, never_called]).run("item")

        assert result.response.status is MatchStatus.ERROR
        assert result.response.candidate is None
        assert "TimeoutError" in result.error_message
        assert result.executed_agents == ["a1"]
        assert never_called.calls == []

    def test_agent_error_response_is_kept_as_error(self) -> None:
        error_agent = StubAgent("a1", lambda _: AgentResponse.error("HTTP 503"))
        result = AgentOrchestrator([error_agent]).run("item")
        assert result.response.status is MatchStatus.ERROR
        assert result.error_message == "HTTP 503"

    def test_invalid_return_type_is_error(self) -> None:
        broken = StubAgent("a1", lambda _: {"status": "FOUND"})  # type: ignore[arg-type, return-value]
        result = AgentOrchestrator([broken]).run("item")
        assert result.response.status is MatchStatus.ERROR
        assert "TypeError" in result.error_message

    def test_requires_unique_agents(self) -> None:
        with pytest.raises(ValueError):
            AgentOrchestrator([StubAgent("a", never_found), StubAgent("a", never_found)])
        with pytest.raises(ValueError):
            AgentOrchestrator([])
