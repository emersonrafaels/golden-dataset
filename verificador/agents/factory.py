"""Fábrica de agentes: monta a cascata na ordem e com os parâmetros do TOML.

Cada agente recebe a busca sobre a sua KB (reconstruída se a base de origem mudou) e
o decisor LLM com o modelo configurado (`[llm] model` ou `[agents.<nome>] model`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import ClassVar

from verificador.agents.base import CatalogMatchAgent, MatchAgent, MatchDecider
from verificador.agents.deciders import LlmDecider
from verificador.agents.lpu import LpuAgent
from verificador.agents.material_banco import MaterialBancoAgent
from verificador.agents.nlpu_pricing import NlpuPricingAgent
from verificador.agents.prompts import PromptBuilder
from verificador.config import AppSettings
from verificador.knowledge import KnowledgeBaseRepository
from verificador.llm import LlmClient


class MissingCredentialsError(RuntimeError):
    """Faltam as credenciais dos provedores usados pelos agentes."""


class AgentFactory:
    """Cria agentes a partir de `AppSettings`.

    Para trocar a implementação de um agente, registre outra classe com `register`
    (ou injete agentes prontos no orquestrador): o restante do pipeline depende apenas
    do Protocol `MatchAgent`.
    """

    _DEFAULT_REGISTRY: ClassVar[Mapping[str, type[CatalogMatchAgent]]] = {
        MaterialBancoAgent.name: MaterialBancoAgent,
        NlpuPricingAgent.name: NlpuPricingAgent,
        LpuAgent.name: LpuAgent,
    }

    def __init__(self, settings: AppSettings, llm_client: LlmClient | None = None) -> None:
        """Prepara o registro de agentes, o repositório de KBs e o cliente de LLM.

        Args:
            settings: Configuração validada da aplicação.
            llm_client: Cliente de LLM pronto (testes); None cria um a partir de `[llm]`.
        """
        self._settings = settings
        self._registry: dict[str, type[CatalogMatchAgent]] = dict(self._DEFAULT_REGISTRY)
        self._repository = KnowledgeBaseRepository(settings)
        self._llm = llm_client

    @property
    def available(self) -> list[str]:
        """Nomes dos agentes que a fábrica sabe criar."""
        return sorted(self._registry)

    @property
    def repository(self) -> KnowledgeBaseRepository:
        """Repositório das KBs dos agentes."""
        return self._repository

    def candidate_type(self, name: str) -> str | None:
        """Tipo de candidato devolvido pelo agente, sem instanciá-lo.

        Args:
            name: Nome do agente.

        Returns:
            Valor do `CandidateType`, ou None se o agente não estiver registrado.
        """
        agent_cls = self._registry.get(name)
        return agent_cls.candidate_type.value if agent_cls else None

    def register(self, name: str, agent_cls: type[CatalogMatchAgent]) -> None:
        """Registra (ou substitui) a classe usada para um nome de agente.

        Args:
            name: Nome do agente, igual à chave de `[agents.<nome>]` no TOML.
            agent_cls: Classe instanciada quando o agente for criado.
        """
        self._registry[name] = agent_cls

    def decider_for(self, name: str) -> MatchDecider:
        """Decisor LLM do agente, com o modelo dele.

        Args:
            name: Nome do agente.

        Returns:
            `LlmDecider` com o cliente compartilhado da fábrica.
        """
        if self._llm is None:
            self._llm = LlmClient(self._settings.llm)
        return LlmDecider(self._llm, self._settings.model_for(name))

    def create(self, name: str) -> CatalogMatchAgent:
        """Instancia um agente com seu limiar, sua KB indexada e seu decisor.

        Args:
            name: Nome do agente a criar.

        Returns:
            Agente pronto para uso.

        Raises:
            ValueError: Se o agente não estiver registrado ou não tiver bloco de
                parâmetros ou de prompt na configuração.
            FileNotFoundError: Se a base de origem do agente não existir.
        """
        if name not in self._registry:
            raise ValueError(f"agente desconhecido: {name!r}. Disponíveis: {self.available}")
        if name not in self._settings.agents:
            raise ValueError(f"agente {name!r} sem bloco [agents.{name}] na configuração")
        if name not in self._settings.prompts.agents:
            raise ValueError(f"agente {name!r} sem bloco [prompts.agents.{name}] no prompts.toml")
        return self._registry[name](
            settings=self._settings.agents[name],
            retriever=self._repository.retriever(name),
            normalizer=self._repository.normalizer,
            matching=self._settings.matching,
            prompt_builder=PromptBuilder(
                self._settings.prompts.agents[name], self._settings.prompts.response_format
            ),
            decider=self.decider_for(name),
            top_k=self._settings.retrieval.top_k,
        )

    def create_chain(self, order: Sequence[str] | None = None) -> list[MatchAgent]:
        """Cria os agentes na ordem pedida (padrão: `orchestrator.agent_order`).

        Args:
            order: Nomes dos agentes na ordem da cascata. Se None ou vazio, usa a
                ordem configurada.

        Returns:
            Agentes na ordem pedida.

        Raises:
            ValueError: Se a ordem tiver nomes repetidos ou algum agente não puder
                ser criado.
            MissingCredentialsError: Falta credencial de algum provedor usado.
        """
        names = list(order or self._settings.orchestrator.agent_order)
        if len(set(names)) != len(names):
            raise ValueError(f"ordem de agentes com repetição: {names}")
        if missing := self._settings.missing_credentials():
            raise MissingCredentialsError(
                f"falta credencial do LLM: {', '.join(missing)}. Preencha config/.secrets.toml "
                "ou escolha outro provedor."
            )
        return [self.create(name) for name in names]
