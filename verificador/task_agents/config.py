"""Configuração de um agente e o armazenamento dos agentes criados no painel."""

from __future__ import annotations

import re
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator

from verificador.golden.genai import KINDS

MAX_EXAMPLES = 10
_ID = re.compile(r"[0-9a-f]{12}")


class MissingCredentialsError(ValueError):
    """Falta a credencial do provedor escolhido."""


class AgentConfig(BaseModel):
    """Um agente: a tarefa que faz, o modelo que usa e as instruções que segue."""

    model_config = ConfigDict(frozen=True, str_strip_whitespace=True)

    id: str = Field(default="", description="vazio até ser salvo")
    name: str = Field(min_length=1, max_length=80)
    kind: str = Field(description="tipo de caso, o mesmo dos Golden Datasets que ele responde")
    model: str = Field(min_length=1, max_length=200, description='"provedor:modelo"')
    instructions: str = Field(min_length=1, max_length=40_000)
    examples: int = Field(
        default=3,
        ge=0,
        le=MAX_EXAMPLES,
        description="exemplos da memória enviados com cada caso, os mais parecidos primeiro",
    )
    use_rubric: bool = Field(default=False, description="envia também a rubrica do dataset")
    updated_at: datetime | None = None

    @field_validator("kind", mode="after")
    @classmethod
    def _known_kind(cls, value: str) -> str:
        """Confere o tipo de caso.

        Args:
            value: Tipo informado.

        Returns:
            O próprio tipo.

        Raises:
            ValueError: Se o tipo não existir.
        """
        if value not in KINDS:
            raise ValueError(f"tipo de caso desconhecido: {value}")
        return value


class AgentStore:
    """Agentes salvos, um JSON por agente."""

    def __init__(self, root: Path) -> None:
        """Guarda a pasta dos agentes (criada na primeira gravação).

        Args:
            root: Normalmente `data/agents`.
        """
        self._root = root
        self._lock = threading.Lock()

    def all(self) -> list[AgentConfig]:
        """Agentes salvos, em ordem alfabética."""
        agents = [
            AgentConfig.model_validate_json(path.read_text(encoding="utf-8"))
            for path in self._root.glob("*.json")
            if _ID.fullmatch(path.stem)
        ]
        return sorted(agents, key=lambda a: (a.name.casefold(), a.id))

    def get(self, agent_id: str) -> AgentConfig:
        """Agente pelo ID.

        Args:
            agent_id: ID do agente.

        Returns:
            Configuração salva.

        Raises:
            KeyError: Se o agente não existir.
        """
        path = self._path(agent_id)
        if not path.exists():
            raise KeyError(f"agente {agent_id} não encontrado")
        return AgentConfig.model_validate_json(path.read_text(encoding="utf-8"))

    def find(self, name_or_id: str) -> AgentConfig:
        """Agente pelo ID ou pelo nome, sem diferenciar maiúsculas.

        Args:
            name_or_id: ID ou nome.

        Returns:
            Configuração salva.

        Raises:
            KeyError: Se nenhum agente, ou mais de um, tiver esse nome.
        """
        agents = self.all()
        wanted = name_or_id.strip().casefold()
        found = [a for a in agents if a.id == name_or_id or a.name.casefold() == wanted]
        if len(found) == 1:
            return found[0]
        if found:
            ids = ", ".join(a.id for a in found)
            raise KeyError(f"há {len(found)} agentes chamados “{name_or_id}”; use o ID: {ids}")
        names = ", ".join(a.name for a in agents) or "nenhum"
        raise KeyError(f"agente “{name_or_id}” não encontrado; salvos: {names}")

    def save(self, agent: AgentConfig, agent_id: str | None = None) -> AgentConfig:
        """Cria um agente ou substitui um existente.

        Args:
            agent: Configuração a gravar; o `id` dela é ignorado.
            agent_id: Agente a substituir; None cria um novo.

        Returns:
            Configuração gravada, com ID e data.

        Raises:
            KeyError: Se o agente a substituir não existir.
        """
        with self._lock:
            if agent_id is not None:
                self.get(agent_id)
            saved = agent.model_copy(
                update={"id": agent_id or uuid.uuid4().hex[:12], "updated_at": datetime.now(UTC)}
            )
            self._root.mkdir(parents=True, exist_ok=True)
            self._path(saved.id).write_text(saved.model_dump_json(indent=2), encoding="utf-8")
        return saved

    def delete(self, agent_id: str) -> None:
        """Remove um agente; os testes já feitos guardam a cópia da configuração.

        Args:
            agent_id: ID do agente.

        Raises:
            KeyError: Se o agente não existir.
        """
        with self._lock:
            self.get(agent_id)
            self._path(agent_id).unlink()

    def _path(self, agent_id: str) -> Path:
        """Arquivo do agente; só aceita IDs gerados aqui (o valor vem da URL).

        Args:
            agent_id: ID do agente.

        Returns:
            Caminho do JSON.

        Raises:
            KeyError: Se o ID não tiver o formato esperado.
        """
        if not _ID.fullmatch(agent_id):
            raise KeyError(f"agente {agent_id!r} não encontrado")
        return self._root / f"{agent_id}.json"
