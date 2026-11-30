"""Knowledge Builder MOCK: enriquece a base de origem e publica a KB de um agente.

O Knowledge Builder real chama um LLM, só nos itens que mudaram, e preenche os 11
campos de enriquecimento (intenção técnica, tipo, sinônimos, palavras-chave,
aplicações típicas, "não confundir com", unidades compatíveis, query contextual,
sensível à dimensão, substituível por outra dimensão, dimensões). Este mock produz o
mesmo formato de forma determinística:

1. Itens com enriquecimento curado (`curated_enrichment.json`) usam a curadoria, como
   se fosse a resposta já validada do LLM.
2. Os demais recebem os campos pelas regras de `config/knowledge_builder.toml`:
   intenção e tipo por termos, sinônimos por grupos de termos equivalentes, unidades
   compatíveis por família, dimensões pelos tokens numéricos do nome e "não confundir
   com" pelos itens irmãos (mesmo termo inicial) da própria base.
"""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from loguru import logger
from pydantic import BaseModel, ConfigDict, Field

from verificador.knowledge.models import CatalogItem, KnowledgeBase, SourceInfo, SourceItem
from verificador.knowledge.text import TextNormalizer

BUILDER_VERSION = "mock-knowledge-builder/1"
FICTITIOUS_NOTICE = (
    "Base FICTÍCIA para os mocks, no formato do Knowledge Builder (nome técnico + unidade "
    "+ 11 campos de enriquecimento). Não representa o catálogo real."
)


class IntentRule(BaseModel):
    """Regra de intenção técnica: se algum termo aparece no nome, vale esta intenção."""

    model_config = ConfigDict(frozen=True)

    terms: tuple[str, ...] = Field(min_length=1)
    technical_intent: str
    item_type: str


class DefaultIntent(BaseModel):
    """Intenção usada quando nenhuma regra casa com o nome."""

    model_config = ConfigDict(frozen=True)

    technical_intent: str = "uso geral"
    item_type: str = "material"


class BuilderRules(BaseModel):
    """Regras do mock, lidas de `config/knowledge_builder.toml`."""

    model_config = ConfigDict(frozen=True)

    synonym_groups: tuple[tuple[str, ...], ...] = ()
    intents: tuple[IntentRule, ...] = ()
    default_intent: DefaultIntent = Field(default_factory=DefaultIntent)
    unit_families: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    max_siblings: int = Field(default=3, ge=0)

    @classmethod
    def from_toml(cls, path: Path) -> BuilderRules:
        """Lê as regras do TOML do Knowledge Builder.

        Args:
            path: Caminho do `knowledge_builder.toml`.

        Returns:
            Regras validadas.

        Raises:
            FileNotFoundError: Se o arquivo não existir.
            pydantic.ValidationError: Se o conteúdo não seguir o formato esperado.
        """
        with path.open("rb") as file:
            raw = tomllib.load(file)
        return cls(
            synonym_groups=tuple(tuple(g) for g in raw.get("synonyms", {}).get("groups", [])),
            intents=tuple(IntentRule(**rule) for rule in raw.get("intents", [])),
            default_intent=DefaultIntent(**raw.get("default_intent", {})),
            unit_families={k: tuple(v) for k, v in raw.get("unit_families", {}).items()},
            max_siblings=raw.get("siblings", {}).get("max_per_item", 3),
        )


def load_curated_enrichment(path: Path) -> dict[str, dict[str, Any]]:
    """Lê a curadoria (enriquecimento validado) indexada pelo código do item.

    Args:
        path: JSON com a chave `items` -> {code: campos}.

    Returns:
        Campos curados por código; vazio se o arquivo não existir.
    """
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as file:
        return dict(json.load(file).get("items", {}))


class KnowledgeBuilder:
    """Transforma a base de origem em KB enriquecida (mock determinístico do LLM)."""

    def __init__(
        self,
        rules: BuilderRules,
        curated: dict[str, dict[str, Any]],
        normalizer: TextNormalizer,
    ) -> None:
        """Guarda regras, curadoria e normalizador.

        Args:
            rules: Regras de enriquecimento do mock.
            curated: Enriquecimento curado por código de item.
            normalizer: Normalizador de textos e unidades.
        """
        self._rules = rules
        self._curated = curated
        self._normalizer = normalizer

    def build(
        self,
        agent: str,
        catalog: str,
        items: Sequence[SourceItem],
        source: SourceInfo,
        fingerprint: str,
    ) -> KnowledgeBase:
        """Enriquece todos os itens e monta a KB publicada do agente.

        Args:
            agent: Nome do agente dono da KB.
            catalog: Nome do catálogo exibido.
            items: Itens da base de origem.
            source: Proveniência (arquivo, hash e quantidade de itens).
            fingerprint: Impressão digital de base + curadoria + regras + builder.

        Returns:
            KB pronta para gravar e indexar.
        """
        built_at = datetime.now(UTC)
        enriched = tuple(self.enrich(item, items) for item in items)
        curated = sum(item.enrichment == "curated" for item in enriched)
        logger.info(
            "KB de {agent} construída: {items} itens ({curated} revisados)",
            agent=agent,
            items=len(enriched),
            curated=curated,
            fingerprint=fingerprint[:12],
            event="knowledge_base_built",
        )
        return KnowledgeBase(
            agent=agent,
            catalog=catalog,
            version=f"{built_at:%Y%m%d}-{source.sha256[:8]}",
            fingerprint=fingerprint,
            built_at=built_at,
            builder=BUILDER_VERSION,
            source=source,
            notice=FICTITIOUS_NOTICE,
            items=enriched,
        )

    def enrich(self, item: SourceItem, base: Sequence[SourceItem]) -> CatalogItem:
        """Enriquece um item: curadoria quando houver; senão, regras do mock.

        Args:
            item: Item da base de origem.
            base: Base inteira (para achar os itens irmãos de "não confundir com").

        Returns:
            Item com os 11 campos de enriquecimento.
        """
        fields = self._rules_enrichment(item, base)
        curated = self._curated.get(item.code)
        if curated:
            fields.update({k: v for k, v in curated.items() if k in CatalogItem.model_fields})
            fields["enrichment"] = "curated"
        return CatalogItem(
            code=item.code,
            technical_name=item.technical_name,
            unit=item.unit,
            metadata=item.metadata,
            **fields,
        )

    # -- Regras ------------------------------------------------------------------------

    def _rules_enrichment(self, item: SourceItem, base: Sequence[SourceItem]) -> dict[str, Any]:
        """Campos de enriquecimento gerados só por regras.

        Args:
            item: Item da base de origem.
            base: Base inteira.

        Returns:
            Dicionário campo -> valor no formato de `CatalogItem`.
        """
        intent, item_type = self._intent(item.technical_name)
        dimensions = self._dimensions(item.technical_name)
        return {
            "technical_intent": intent,
            "item_type": item_type,
            "synonyms": self._synonyms(item.technical_name),
            "keywords": tuple(dict.fromkeys(self._normalizer.words(item.technical_name))),
            "typical_applications": (),
            "do_not_confuse_with": self._siblings(item, base),
            "compatible_units": self._compatible_units(item.unit),
            "contextual_query": f"{item.technical_name} ({intent})",
            "dimension_sensitive": bool(dimensions),
            "replaceable_by_other_dimension": (
                "não: a dimensão faz parte da especificação" if dimensions else "não se aplica"
            ),
            "dimensions": dimensions,
            "enrichment": "rules",
        }

    def _intent(self, name: str) -> tuple[str, str]:
        """Intenção técnica e tipo pela primeira regra cujo termo aparece no nome.

        Args:
            name: Nome técnico.

        Returns:
            Tupla (intenção técnica, tipo do item).
        """
        tokens = self._normalizer.tokenize(name)
        for rule in self._rules.intents:
            if any(self._normalizer.contains_phrase(tokens, term) for term in rule.terms):
                return rule.technical_intent, rule.item_type
        default = self._rules.default_intent
        return default.technical_intent, default.item_type

    def _synonyms(self, name: str) -> tuple[str, ...]:
        """Sinônimos trocando, no nome, um termo pelos equivalentes do mesmo grupo.

        Args:
            name: Nome técnico.

        Returns:
            Sinônimos gerados (sem repetir o próprio nome).
        """
        lowered = name.lower()
        normalized_name = self._normalizer.normalize(name)
        synonyms: list[str] = []
        for group in self._rules.synonym_groups:
            for term in group:
                if f" {self._normalizer.normalize(term)} " not in f" {normalized_name} ":
                    continue
                pattern = re.compile(rf"(?<!\w){re.escape(term.lower())}(?!\w)")
                for other in group:
                    if other != term and pattern.search(lowered):
                        synonyms.append(pattern.sub(other, lowered, count=1))
                break
        return tuple(dict.fromkeys(s for s in synonyms if s != lowered))

    def _dimensions(self, name: str) -> tuple[str, ...]:
        """Dimensões do nome: os tokens normalizados que contêm dígitos (ex.: 44u, 60x60).

        Ficam no mesmo formato dos tokens do item do orçamento, para a regra de
        dimensão comparar termo a termo.

        Args:
            name: Nome técnico.

        Returns:
            Tokens numéricos, sem repetição, na ordem do nome.
        """
        words = self._normalizer.words(name)
        return tuple(dict.fromkeys(w for w in words if any(ch.isdigit() for ch in w)))

    def _compatible_units(self, unit: str) -> tuple[str, ...]:
        """Unidades compatíveis pela família da unidade canônica.

        Args:
            unit: Unidade da base de origem.

        Returns:
            Unidades da família, ou só a própria unidade se não houver família.
        """
        return self._rules.unit_families.get(self._normalizer.normalize_unit(unit), (unit,))

    def _siblings(self, item: SourceItem, base: Sequence[SourceItem]) -> tuple[str, ...]:
        """Itens irmãos (mesmo termo inicial) mais parecidos, para "não confundir com".

        Args:
            item: Item da base de origem.
            base: Base inteira.

        Returns:
            Até `max_siblings` nomes técnicos de itens irmãos, do mais parecido ao menos.
        """
        words = self._normalizer.words(item.technical_name)
        if not words or self._rules.max_siblings == 0:
            return ()
        tokens = set(words)
        siblings = []
        for other in base:
            other_words = self._normalizer.words(other.technical_name)
            if other.code == item.code or not other_words or other_words[0] != words[0]:
                continue
            # Irmão contido no próprio nome faria o item descartar a si mesmo.
            if set(other_words) <= tokens:
                continue
            overlap = len(tokens & set(other_words)) / len(tokens | set(other_words))
            siblings.append((-overlap, other.code, other.technical_name))
        return tuple(name for _, _, name in sorted(siblings)[: self._rules.max_siblings])
