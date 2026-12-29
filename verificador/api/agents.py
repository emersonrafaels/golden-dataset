"""Rotas e serviço dos agentes: criar, editar e experimentar num caso avulso."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from verificador.api.lab import GoldenLabService, or_404
from verificador.config import AppSettings
from verificador.golden.lab import LabDraft
from verificador.golden.lab_store import LabVersion
from verificador.llm import LlmClient
from verificador.pricing import CostEstimator
from verificador.task_agents import (
    AgentConfig,
    AgentContext,
    AgentRunner,
    AgentStore,
    build_prompt,
    require_credentials,
    usage_of,
)


class TryRequest(BaseModel):
    """Um caso avulso para o agente, salvo ou não, no contexto de um Golden Dataset."""

    agent: AgentConfig
    version: str | None = Field(default=None, description="versão congelada")
    draft: LabDraft | None = Field(
        default=None, description="rascunho do navegador; sem ele nem versão, o exemplo do tipo"
    )
    text: str = Field(min_length=1, max_length=200_000)
    context: str = Field(default="", max_length=200_000)


class AgentService:
    """Agentes salvos e o teste de um caso por vez."""

    def __init__(
        self, settings: AppSettings, store: AgentStore, client: LlmClient, lab: GoldenLabService
    ) -> None:
        """Guarda as dependências.

        Args:
            settings: Configuração (provedores e preços).
            store: Agentes salvos.
            client: Cliente de LLM.
            lab: Golden Lab, de onde vêm as classes, a base de apoio e os exemplos.
        """
        self._settings = settings
        self._store = store
        self._client = client
        self._lab = lab
        self._costs = CostEstimator(settings.llm)

    def _context(self, request: TryRequest) -> AgentContext:
        """Contexto do dataset escolhido."""
        source: LabDraft | LabVersion
        if request.version:
            source = self._lab.frozen(request.version)
        else:
            source = request.draft or self._lab.example(request.agent.kind)
        return AgentContext.of(source)

    def preview(self, request: TryRequest) -> dict[str, Any]:
        """O que o modelo receberia, sem chamá-lo.

        Args:
            request: Agente, dataset e caso.

        Returns:
            Sistema, mensagem e formato da resposta.
        """
        prompt = build_prompt(request.agent, self._context(request), request.text, request.context)
        return {
            "system": prompt.system,
            "user": prompt.user,
            "schema": prompt.schema.model_json_schema(),
        }

    def try_case(self, request: TryRequest) -> dict[str, Any]:
        """Responde um caso avulso.

        Args:
            request: Agente, dataset e caso.

        Returns:
            Resposta, justificativa e consumo.

        Raises:
            MissingCredentialsError: Se faltar a credencial do provedor.
            ProviderError: Se o provedor falhar.
        """
        runner = AgentRunner(self._client, request.agent, self._context(request))
        require_credentials(self._settings, request.agent.model)
        answer = runner.answer(request.text, request.context)
        output = answer.output
        return {
            "label": output.label,
            "answer": output.answer,
            "sources": output.sources,
            "detail": output.detail,
            "usage": usage_of(answer.calls, self._costs).model_dump(mode="json"),
        }


def create_agents_router(service: AgentService, store: AgentStore) -> APIRouter:
    """Rotas `/api/agents/*`.

    Args:
        service: Serviço dos agentes.
        store: Agentes salvos.

    Returns:
        Roteador a incluir na aplicação.
    """
    router = APIRouter(prefix="/api/agents")

    @router.get("")
    def agents() -> list[AgentConfig]:
        """Agentes salvos."""
        return store.all()

    @router.post("")
    def create(agent: AgentConfig) -> AgentConfig:
        """Cria um agente."""
        return store.save(agent)

    @router.put("/{agent_id}")
    def update(agent_id: str, agent: AgentConfig) -> AgentConfig:
        """Substitui um agente; os testes já feitos guardam a configuração usada."""
        return or_404(lambda: store.save(agent, agent_id))

    @router.delete("/{agent_id}")
    def delete(agent_id: str) -> dict[str, bool]:
        """Remove um agente."""
        or_404(lambda: store.delete(agent_id))
        return {"deleted": True}

    @router.post("/preview")
    def preview(body: TryRequest) -> dict[str, Any]:
        """O prompt que o modelo receberia (não chama o modelo)."""
        return or_404(lambda: service.preview(body))

    @router.post("/try")
    def try_case(body: TryRequest) -> dict[str, Any]:
        """Responde um caso avulso (chama o modelo)."""
        return or_404(lambda: service.try_case(body))

    return router
