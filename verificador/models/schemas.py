"""Contratos de dados do pipeline (Pydantic v2).

Identificadores, campos e colunas em inglês; textos para pessoas (justificativas,
mensagens) em português. `InferenceRecord` define as colunas do dataset de saída, que
é a base dos candidatos a Golden Dataset.
"""

from __future__ import annotations

import math
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class CandidateType(StrEnum):
    """Catálogo de onde veio o candidato (nomes próprios dos catálogos do banco)."""

    MATERIAL_BANCO = "MATERIAL_BANCO"
    NLPU_PRICING = "NLPU_PRICING"
    LPU = "LPU"


class MatchStatus(StrEnum):
    """Resultado de um agente ou do fluxo completo."""

    FOUND = "FOUND"
    NOT_FOUND = "NOT_FOUND"
    ERROR = "ERROR"


class BudgetItem(BaseModel):
    """Item de orçamento enviado aos agentes: nome e, quando houver, unidade."""

    model_config = ConfigDict(frozen=True, str_strip_whitespace=True)

    item_id: str = Field(min_length=1)
    item_name: str = Field(min_length=1)
    unit: str | None = None

    @field_validator("unit", mode="before")
    @classmethod
    def _blank_unit_to_none(cls, value: Any) -> Any:
        """Unidade vazia ou NaN (vinda do pandas) vira None.

        Args:
            value: Unidade como veio do dataset.

        Returns:
            Unidade sem espaços nas pontas, ou None se estiver vazia ou for NaN.
        """
        if value is None or (isinstance(value, float) and math.isnan(value)):
            return None
        text = str(value).strip()
        return text or None


class DecisionTrace(BaseModel):
    """Como um agente chegou à resposta: modelo, tokens e candidatos recuperados.

    Não faz parte da resposta do agente para o negócio; serve à auditoria e ao painel.
    """

    model_config = ConfigDict(frozen=True)

    model: str | None = Field(default=None, description="'provedor:modelo' pedido")
    resolved_model: str | None = Field(default=None, description="id que o provedor diz ter usado")
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cached: bool = Field(default=False, description="resposta reaproveitada do cache em disco")
    retrieved: tuple[str, ...] = Field(
        default=(), description="códigos recuperados da KB, em ordem"
    )
    raw_score: float | None = Field(
        default=None, description="score devolvido pelo LLM, mesmo abaixo do limiar"
    )


class AgentResponse(BaseModel):
    """Resposta padronizada de qualquer agente de match contextual (mock ou LLM real).

    Regras de negócio:
    - FOUND exige candidato e tipo de candidato.
    - NOT_FOUND e ERROR têm candidato e tipo nulos.
    - ERROR representa falha técnica, nunca ausência de equivalência.
    - O score fica entre 0 e 1 e não existe sem candidato (não se inventa score).
    """

    model_config = ConfigDict(frozen=True)

    candidate: str | None = None
    candidate_code: str | None = Field(default=None, description="código do item na KB")
    score: float | None = Field(default=None, ge=0.0, le=1.0)
    justification: str | None = None
    candidate_type: CandidateType | None = None
    status: MatchStatus
    trace: DecisionTrace | None = None

    @model_validator(mode="after")
    def _check_status_rules(self) -> Self:
        """Garante a coerência entre status, candidato, tipo e score.

        Returns:
            A própria resposta, quando válida.

        Raises:
            ValueError: Se FOUND vier sem candidato ou tipo, se NOT_FOUND/ERROR
                vierem com candidato ou tipo, ou se houver score sem candidato.
        """
        if self.status is MatchStatus.FOUND:
            if not self.candidate:
                raise ValueError("status FOUND exige candidato")
            if self.candidate_type is None:
                raise ValueError("status FOUND exige candidate_type")
        else:
            if self.candidate is not None:
                raise ValueError(f"status {self.status} deve ter candidato nulo")
            if self.candidate_type is not None:
                raise ValueError(f"status {self.status} deve ter candidate_type nulo")
        if self.candidate is None and self.score is not None:
            raise ValueError("score não pode ser informado sem candidato")
        return self

    @classmethod
    def found(
        cls,
        candidate: str,
        score: float,
        justification: str,
        candidate_type: CandidateType,
        candidate_code: str | None = None,
        trace: DecisionTrace | None = None,
    ) -> Self:
        """Atalho para uma resposta com candidato válido.

        Args:
            candidate: Nome técnico do candidato encontrado.
            score: Score do candidato, entre 0 e 1.
            justification: Explicação de como o candidato foi escolhido.
            candidate_type: Catálogo de onde veio o candidato.
            candidate_code: Código do candidato na KB.
            trace: Rastro da decisão (modo, modelo, tokens).

        Returns:
            Resposta com status FOUND.
        """
        return cls(
            candidate=candidate,
            candidate_code=candidate_code,
            score=score,
            justification=justification,
            candidate_type=candidate_type,
            status=MatchStatus.FOUND,
            trace=trace,
        )

    @classmethod
    def not_found(cls, justification: str, trace: DecisionTrace | None = None) -> Self:
        """Atalho para ausência de candidato acima do limiar.

        Args:
            justification: Explicação de por que nenhum candidato foi aceito.
            trace: Rastro da decisão.

        Returns:
            Resposta com status NOT_FOUND, sem candidato nem score.
        """
        return cls(justification=justification, status=MatchStatus.NOT_FOUND, trace=trace)

    @classmethod
    def error(cls, justification: str, trace: DecisionTrace | None = None) -> Self:
        """Atalho para falha técnica.

        Args:
            justification: Descrição da falha.
            trace: Rastro da decisão, quando houver.

        Returns:
            Resposta com status ERROR, sem candidato nem score.
        """
        return cls(justification=justification, status=MatchStatus.ERROR, trace=trace)


class AgentExecution(BaseModel):
    """Registro de uma chamada a um agente dentro do fluxo."""

    model_config = ConfigDict(frozen=True)

    agent_name: str
    status: MatchStatus
    latency_ms: float = Field(ge=0.0)
    justification: str | None = None
    trace: DecisionTrace | None = None


class OrchestrationResult(BaseModel):
    """Resultado do fluxo completo de agentes para um item."""

    model_config = ConfigDict(frozen=True)

    response: AgentResponse
    executions: tuple[AgentExecution, ...]
    total_latency_ms: float = Field(ge=0.0)
    error_message: str | None = None

    @property
    def executed_agents(self) -> list[str]:
        """Nomes dos agentes chamados, na ordem."""
        return [execution.agent_name for execution in self.executions]

    @property
    def latency_by_agent(self) -> dict[str, float]:
        """Latência de cada agente chamado, em milissegundos."""
        return {e.agent_name: round(e.latency_ms, 4) for e in self.executions}

    @property
    def trace_by_agent(self) -> dict[str, dict[str, Any]]:
        """Rastro da decisão de cada agente chamado (modelo, tokens, recuperados)."""
        return {e.agent_name: e.trace.model_dump(mode="json") for e in self.executions if e.trace}

    @property
    def tokens(self) -> tuple[int, int]:
        """Tokens de entrada e de saída somados entre os agentes chamados."""
        traces = [e.trace for e in self.executions if e.trace]
        return sum(t.input_tokens for t in traces), sum(t.output_tokens for t in traces)


class InferenceRecord(BaseModel):
    """Linha do dataset de saída. Os nomes dos campos são os nomes das colunas.

    As 12 primeiras colunas são as exigidas; as demais são complementares, úteis para
    rastrear a origem de cada linha quando o resultado virar candidato a Golden Dataset.
    """

    model_config = ConfigDict(frozen=True)

    REQUIRED_COLUMNS: ClassVar[tuple[str, ...]] = (
        "item_id",
        "item_name",
        "candidate",
        "score",
        "justification",
        "candidate_type",
        "status",
        "executed_agents",
        "latency_ms",
        "pipeline_version",
        "executed_at",
        "error_message",
    )

    item_id: str
    item_name: str
    unit: str | None = None
    candidate: str | None = None
    candidate_code: str | None = None
    score: float | None = None
    justification: str | None = None
    candidate_type: CandidateType | None = None
    status: MatchStatus
    executed_agents: str
    latency_ms: float = Field(ge=0.0)
    latency_by_agent_ms: str
    trace_by_agent: str = "{}"
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    pipeline_version: str
    run_id: str
    executed_at: datetime
    error_message: str | None = None

    @classmethod
    def column_names(cls) -> list[str]:
        """Nomes das colunas na ordem dos campos.

        Returns:
            Nomes dos campos (colunas do dataset de saída).
        """
        return list(cls.model_fields)

    def to_row(self) -> dict[str, Any]:
        """Linha pronta para o DataFrame, com enums como texto.

        Returns:
            Dicionário coluna -> valor.
        """
        return self.model_dump(mode="python") | {
            "candidate_type": self.candidate_type.value if self.candidate_type else None,
            "status": self.status.value,
        }
