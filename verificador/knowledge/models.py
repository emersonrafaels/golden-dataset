"""Modelos da base de conhecimento: item de origem, item enriquecido e KB publicada.

Fluxo (como na arquitetura do Verificador):
    base de origem (nome técnico + unidade) -> Knowledge Builder (11 campos)
    -> KB publicada por agente -> índice de busca -> agente de match.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class SourceItem(BaseModel):
    """Item da base de origem, como está no banco: só nome técnico, unidade e atributos."""

    model_config = ConfigDict(frozen=True, str_strip_whitespace=True)

    code: str = Field(min_length=1)
    technical_name: str = Field(min_length=1)
    unit: str = Field(min_length=1)
    metadata: dict[str, str | float | int] = Field(
        default_factory=dict,
        description="demais colunas da base (preço, código LPU, fornecimento...)",
    )


class CatalogItem(BaseModel):
    """Item enriquecido pelo Knowledge Builder (os 11 campos de enriquecimento).

    `technical_name` e `unit` vêm da base de origem; `metadata` guarda o que é
    específico de cada catálogo (código LPU, preço de referência, fornecimento...).
    """

    model_config = ConfigDict(frozen=True)

    code: str
    technical_name: str
    unit: str
    technical_intent: str = ""
    item_type: str = ""
    synonyms: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    typical_applications: tuple[str, ...] = ()
    do_not_confuse_with: tuple[str, ...] = ()
    compatible_units: tuple[str, ...] = ()
    contextual_query: str = ""
    dimension_sensitive: bool = False
    replaceable_by_other_dimension: str = "não se aplica"
    dimensions: tuple[str, ...] = ()
    metadata: dict[str, str | float | int] = Field(default_factory=dict)
    enrichment: str = Field(
        default="rules", description="origem do enriquecimento: 'curated' (LLM validado) ou 'rules'"
    )


class SourceInfo(BaseModel):
    """Proveniência da KB: de qual base de origem ela foi gerada."""

    model_config = ConfigDict(frozen=True)

    file: str
    sha256: str
    items: int = Field(ge=0)


class KnowledgeBase(BaseModel):
    """KB de um agente: o catálogo enriquecido inteiro, com versão e proveniência."""

    model_config = ConfigDict(frozen=True)

    agent: str = ""
    catalog: str = ""
    version: str = ""
    fingerprint: str = Field(
        default="", description="hash de base + curadoria + regras + versão do builder"
    )
    built_at: datetime | None = None
    builder: str = ""
    source: SourceInfo | None = None
    notice: str = ""
    items: tuple[CatalogItem, ...] = Field(min_length=1)

    @classmethod
    def from_json(cls, path: Path) -> KnowledgeBase:
        """Lê e valida a KB a partir de um arquivo JSON.

        Args:
            path: Caminho do JSON publicado pelo Knowledge Builder.

        Returns:
            KB validada.

        Raises:
            FileNotFoundError: Se o arquivo não existir.
            json.JSONDecodeError: Se o conteúdo não for um JSON válido.
            pydantic.ValidationError: Se o JSON não seguir o formato esperado.
        """
        with path.open(encoding="utf-8") as file:
            return cls.model_validate(json.load(file))

    def to_json(self, path: Path) -> None:
        """Grava a KB em JSON legível (UTF-8, indentado), criando o diretório.

        Args:
            path: Caminho do arquivo de destino.
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.model_dump_json(indent=2) + "\n", encoding="utf-8")
