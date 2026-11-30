"""Gabarito do Golden Dataset: desfecho esperado de cada item e sua persistência em CSV.

O gabarito é curado por pessoas (pelo painel web ou editando o CSV). Cada linha diz
o que a cascata *deveria* devolver para o item: FOUND com o tipo de candidato (e,
opcionalmente, o candidato exato) ou NOT_FOUND. ERROR nunca é um desfecho esperado.
"""

from __future__ import annotations

import math
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar, Self

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from verificador.models.schemas import CandidateType, MatchStatus


def _blank_to_none(value: Any) -> Any:
    """Texto vazio, só com espaços ou NaN vira None.

    Args:
        value: Valor como veio do CSV ou da API.

    Returns:
        O valor sem espaços nas pontas, ou None se estiver vazio.
    """
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    if isinstance(value, str):
        return value.strip() or None
    return value


class GoldenLabel(BaseModel):
    """Desfecho esperado de um item. Os nomes dos campos são as colunas do CSV do gabarito.

    Regras:
    - O status esperado é FOUND ou NOT_FOUND (ERROR é falha técnica, não gabarito).
    - FOUND exige o tipo de candidato; o candidato exato é opcional (sem ele, só
      status e tipo são conferidos).
    - NOT_FOUND tem tipo e candidato nulos.
    """

    model_config = ConfigDict(frozen=True, str_strip_whitespace=True)

    COLUMNS: ClassVar[tuple[str, ...]] = (
        "item_id",
        "item_name",
        "unit",
        "expected_status",
        "expected_candidate_type",
        "expected_candidate",
        "notes",
        "updated_at",
    )

    item_id: str = Field(min_length=1)
    item_name: str = Field(min_length=1)
    unit: str | None = None
    expected_status: MatchStatus
    expected_candidate_type: CandidateType | None = None
    expected_candidate: str | None = Field(
        default=None, description="nome técnico esperado; vazio confere só status e tipo"
    )
    notes: str | None = Field(default=None, description="por que este é o desfecho correto")
    updated_at: datetime | None = None

    @field_validator(
        "unit",
        "expected_candidate_type",
        "expected_candidate",
        "notes",
        "updated_at",
        mode="before",
    )
    @classmethod
    def _blank_optional(cls, value: Any) -> Any:
        """Campos opcionais vazios viram None.

        Args:
            value: Valor bruto do campo.

        Returns:
            O valor, ou None se estiver vazio.
        """
        return _blank_to_none(value)

    @model_validator(mode="after")
    def _check_expected_outcome(self) -> Self:
        """Garante um desfecho esperado coerente.

        Returns:
            O próprio rótulo, quando válido.

        Raises:
            ValueError: Se o status esperado for ERROR, se FOUND vier sem tipo ou se
                NOT_FOUND vier com tipo ou candidato.
        """
        if self.expected_status is MatchStatus.ERROR:
            raise ValueError("ERROR não é desfecho esperado; use FOUND ou NOT_FOUND")
        if self.expected_status is MatchStatus.FOUND and self.expected_candidate_type is None:
            raise ValueError("expected_status FOUND exige expected_candidate_type")
        if self.expected_status is MatchStatus.NOT_FOUND and (
            self.expected_candidate_type is not None or self.expected_candidate is not None
        ):
            raise ValueError("expected_status NOT_FOUND não aceita tipo nem candidato")
        return self

    @property
    def expected_outcome(self) -> str:
        """Desfecho resumido: o tipo de candidato ou NOT_FOUND."""
        if self.expected_candidate_type is not None:
            return self.expected_candidate_type.value
        return self.expected_status.value

    def to_row(self) -> dict[str, Any]:
        """Linha do CSV do gabarito.

        Returns:
            Dicionário coluna -> valor, com enums e datas como texto.
        """
        return {
            "item_id": self.item_id,
            "item_name": self.item_name,
            "unit": self.unit or "",
            "expected_status": self.expected_status.value,
            "expected_candidate_type": (
                self.expected_candidate_type.value if self.expected_candidate_type else ""
            ),
            "expected_candidate": self.expected_candidate or "",
            "notes": self.notes or "",
            "updated_at": self.updated_at.isoformat() if self.updated_at else "",
        }


class GoldenDatasetStore:
    """Lê e grava o gabarito em CSV (UTF-8), um item por linha, ordenado por ID."""

    def __init__(self, path: Path) -> None:
        """Guarda o caminho do CSV do gabarito.

        Args:
            path: Caminho do CSV. Ele é criado na primeira gravação.
        """
        self._path = path
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        """Caminho do CSV do gabarito."""
        return self._path

    def load(self) -> list[GoldenLabel]:
        """Lê o gabarito inteiro.

        Returns:
            Rótulos na ordem do arquivo; lista vazia se o arquivo não existir.

        Raises:
            pydantic.ValidationError: Se alguma linha não for um rótulo válido.
        """
        if not self._path.exists():
            return []
        df = pd.read_csv(self._path, dtype=str, keep_default_na=False, encoding="utf-8")
        return [GoldenLabel.model_validate(row) for row in df.to_dict(orient="records")]

    def by_id(self) -> dict[str, GoldenLabel]:
        """Gabarito indexado pelo ID do item.

        Returns:
            Dicionário item_id -> rótulo.
        """
        return {label.item_id: label for label in self.load()}

    def save(self, labels: list[GoldenLabel]) -> None:
        """Grava o gabarito inteiro, ordenado por ID (cria o diretório se preciso).

        Args:
            labels: Rótulos a gravar; substituem o conteúdo atual.
        """
        self._path.parent.mkdir(parents=True, exist_ok=True)
        rows = [label.to_row() for label in sorted(labels, key=lambda lb: lb.item_id)]
        pd.DataFrame(rows, columns=list(GoldenLabel.COLUMNS)).to_csv(
            self._path, index=False, encoding="utf-8"
        )

    def upsert(self, label: GoldenLabel) -> GoldenLabel:
        """Inclui ou substitui o rótulo de um item, registrando a data da alteração.

        Args:
            label: Rótulo do item.

        Returns:
            O rótulo gravado, com `updated_at` preenchido.
        """
        stamped = label.model_copy(update={"updated_at": datetime.now(UTC)})
        with self._lock:
            labels = self.by_id()
            labels[stamped.item_id] = stamped
            self.save(list(labels.values()))
        return stamped

    def delete(self, item_id: str) -> bool:
        """Remove o rótulo de um item.

        Args:
            item_id: ID do item.

        Returns:
            True se o item existia no gabarito.
        """
        with self._lock:
            labels = self.by_id()
            if labels.pop(item_id, None) is None:
                return False
            self.save(list(labels.values()))
        return True
