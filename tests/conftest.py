"""Fixtures compartilhadas pelos testes."""

from __future__ import annotations

import warnings
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from tests.fakes import TEST_PROVIDER, RuleBasedDecider, ScriptedProvider
from verificador import providers
from verificador.agents import AgentFactory, CandidateEvaluation, CatalogMatchAgent, LlmDecider
from verificador.config import AppSettings, load_settings
from verificador.logging_config import LoggingConfigurator
from verificador.models.schemas import AgentResponse, BudgetItem, CandidateType
from verificador.orchestration import AgentOrchestrator


@pytest.fixture(scope="session", autouse=True)
def no_paid_llm() -> Iterator[None]:
    """Decide pelas regras (tests/fakes.py) quando o modelo é "test:...".

    O ambiente `test` usa `[llm] model = "test:regras"`: assim nenhum teste chama
    provedor pago. Os demais modelos seguem o `LlmDecider` real (com provedor falso).
    """
    real_decide = LlmDecider.decide

    def decide(
        self: LlmDecider,
        agent: CatalogMatchAgent,
        item: BudgetItem,
        evaluations: Sequence[CandidateEvaluation],
    ) -> AgentResponse:
        if self.model.startswith(f"{TEST_PROVIDER}:"):
            return RuleBasedDecider(self.model).decide(agent, item, evaluations)
        return real_decide(self, agent, item, evaluations)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(LlmDecider, "decide", decide)
        yield


@pytest.fixture(scope="session")
def settings(tmp_path_factory: pytest.TempPathFactory) -> AppSettings:
    """Configuração do ambiente `test` (decisor de regras), com as KBs numa pasta temporária.

    Assim os testes nunca reescrevem `data/knowledge_bases` nem chamam API paga.
    """
    base = load_settings(env="test")
    LoggingConfigurator(base.logging).configure()  # [test.logging]: só WARNING ou acima
    return base.with_overrides(
        paths={"knowledge_base_dir": tmp_path_factory.mktemp("knowledge_bases")}
    )


@pytest.fixture
def isolated(settings: AppSettings, tmp_path: Path) -> AppSettings:
    """Configuração com as versões e os agentes numa pasta temporária."""
    return settings.with_overrides(
        paths={"golden_lab_dir": tmp_path / "lab", "agents_dir": tmp_path / "agents"}
    )


@pytest.fixture
def client(isolated: AppSettings) -> Any:
    """Cliente HTTP do painel, sem o frontend."""
    pytest.importorskip("fastapi", reason="dependências do painel: pip install -e '.[web]'")
    from verificador.api import create_app

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # aviso de depreciação do httpx no TestClient
        from fastapi.testclient import TestClient
    return TestClient(create_app(isolated, web_dist=None))


@pytest.fixture
def llm() -> Iterator[ScriptedProvider]:
    """Provedor "test" dos agentes: sem rede, com as requisições gravadas."""
    provider = ScriptedProvider()
    providers.set_instance(TEST_PROVIDER, provider)
    yield provider
    providers.clear_instances()


@pytest.fixture(scope="session")
def factory(settings: AppSettings) -> AgentFactory:
    """Fábrica de agentes com o decisor de regras dos testes."""
    return AgentFactory(settings)


@pytest.fixture
def orchestrator(factory: AgentFactory) -> AgentOrchestrator:
    """Orquestrador com os três mocks na ordem padrão."""
    return AgentOrchestrator(factory.create_chain())


@pytest.fixture
def sample_items() -> pd.DataFrame:
    """Dataset pequeno cobrindo os quatro desfechos possíveis."""
    return pd.DataFrame(
        {
            "item_id": ["T-1", "T-2", "T-3", "T-4"],
            "item_name": [
                'Rack 19" 44U para sala online',
                "Tomada 2P+T 20A",
                "Ponto de lógica",
                "Taxa de mobilização especial",
            ],
            "unit": ["UN", "UN", "PT", "VB"],
        }
    )


@dataclass
class StubAgent:
    """Agente falso para testar a orquestração sem depender dos catálogos.

    `behavior` recebe o item e devolve a resposta (ou levanta uma exceção).
    """

    name: str
    behavior: Callable[[BudgetItem], AgentResponse]
    candidate_type: CandidateType = CandidateType.LPU
    calls: list[str] = field(default_factory=list)

    def match(self, item: BudgetItem) -> AgentResponse:
        self.calls.append(item.item_id)
        return self.behavior(item)


def always_found(candidate_type: CandidateType) -> Callable[[BudgetItem], AgentResponse]:
    """Comportamento que sempre encontra candidato."""
    return lambda item: AgentResponse.found(
        candidate=f"candidato de {item.item_name}",
        score=0.9,
        justification="stub",
        candidate_type=candidate_type,
    )


def never_found(_: BudgetItem) -> AgentResponse:
    """Comportamento que nunca encontra candidato."""
    return AgentResponse.not_found("stub sem candidato")


def always_fails(_: BudgetItem) -> AgentResponse:
    """Comportamento que simula uma falha técnica (ex.: timeout da API)."""
    raise TimeoutError("API do agente não respondeu")
