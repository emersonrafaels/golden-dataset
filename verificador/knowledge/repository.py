"""Carga das KBs dos agentes, com reconstrução automática quando a base muda.

Faz o papel de "mudança nas bases -> Knowledge Builder -> publicação da KB" da
arquitetura: a KB publicada guarda a impressão digital de base de origem + curadoria +
regras + versão do builder; se qualquer um mudar, ela é reconstruída na próxima carga.
O índice de busca de cada KB fica em memória, por impressão digital.
"""

from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from loguru import logger

from verificador.config import PROJECT_ROOT, AppSettings
from verificador.knowledge.builder import (
    BUILDER_VERSION,
    BuilderRules,
    KnowledgeBuilder,
    load_curated_enrichment,
)
from verificador.knowledge.models import KnowledgeBase, SourceInfo
from verificador.knowledge.retrieval import HybridRetriever
from verificador.knowledge.sources import SourceCatalogLoader, file_sha256
from verificador.knowledge.text import TextNormalizer


@dataclass(frozen=True, slots=True)
class KnowledgeBaseStatus:
    """Situação da KB publicada de um agente em relação à base de origem.

    Attributes:
        agent: Nome do agente.
        published: Existe KB publicada.
        up_to_date: A impressão digital publicada bate com a atual.
        fingerprint: Impressão digital atual (base + curadoria + regras + builder).
    """

    agent: str
    published: bool
    up_to_date: bool
    fingerprint: str


class KnowledgeBaseRepository:
    """Carrega, reconstrói e indexa as KBs dos agentes configurados."""

    _lock: ClassVar[threading.Lock] = threading.Lock()
    _kb_cache: ClassVar[dict[str, KnowledgeBase]] = {}
    _index_cache: ClassVar[dict[tuple[str, str], HybridRetriever]] = {}

    def __init__(self, settings: AppSettings) -> None:
        """Guarda a configuração e prepara o normalizador compartilhado.

        Args:
            settings: Configuração validada da aplicação.
        """
        self._settings = settings
        self._normalizer = TextNormalizer.from_settings(settings.matching)

    @property
    def normalizer(self) -> TextNormalizer:
        """Normalizador usado pelo builder e pela busca."""
        return self._normalizer

    # -- Impressão digital -------------------------------------------------------------

    def fingerprint(self, agent: str) -> str:
        """Hash de base de origem + curadoria dos seus itens + regras + builder.

        Args:
            agent: Nome do agente.

        Returns:
            Hash hexadecimal.

        Raises:
            FileNotFoundError: Se a base de origem não existir.
        """
        agent_settings = self._settings.agents[agent]
        kb_settings = self._settings.knowledge_builder
        source = self._settings.paths.sources_dir / agent_settings.source
        if not source.exists():
            raise FileNotFoundError(f"base de origem não encontrada: {source}")
        parts = [
            BUILDER_VERSION,
            agent_settings.catalog,
            file_sha256(source),
            file_sha256(kb_settings.rules_file) if kb_settings.rules_file.exists() else "-",
            file_sha256(kb_settings.curated_enrichment)
            if kb_settings.curated_enrichment.exists()
            else "-",
            self._matching_signature(),
        ]
        return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()

    def _matching_signature(self) -> str:
        """Regras de normalização em forma estável (stopwords ordenadas) para o hash.

        Returns:
            JSON determinístico de `[matching]`.
        """
        data = self._settings.matching.model_dump(mode="json")
        data["stopwords"] = sorted(data["stopwords"])
        return json.dumps(data, sort_keys=True, ensure_ascii=False)

    def status(self, agent: str) -> KnowledgeBaseStatus:
        """Diz se a KB publicada está em dia com a base de origem.

        Args:
            agent: Nome do agente.

        Returns:
            Situação da KB.
        """
        current = self.fingerprint(agent)
        path = self._kb_path(agent)
        if not path.exists():
            return KnowledgeBaseStatus(agent, False, False, current)
        published = json.loads(path.read_text(encoding="utf-8")).get("fingerprint", "")
        return KnowledgeBaseStatus(agent, True, published == current, current)

    # -- Carga e construção ------------------------------------------------------------

    def get(self, agent: str) -> KnowledgeBase:
        """KB publicada do agente, reconstruída antes se estiver desatualizada.

        Args:
            agent: Nome do agente.

        Returns:
            KB em dia com a base de origem.

        Raises:
            FileNotFoundError: Sem KB publicada e com `auto_build` desligado.
        """
        fingerprint = self.fingerprint(agent)
        with self._lock:
            cached = self._kb_cache.get(fingerprint)
            if cached is not None:
                return cached
            path = self._kb_path(agent)
            kb = KnowledgeBase.from_json(path) if path.exists() else None
            if kb is None or kb.fingerprint != fingerprint:
                if not self._settings.knowledge_builder.auto_build:
                    if kb is None:
                        raise FileNotFoundError(
                            f"KB não publicada para {agent}: "
                            "rode `python -m verificador.knowledge build`"
                        )
                    logger.warning(
                        "KB de {agent} desatualizada em relação à base de origem",
                        agent=agent,
                        event="knowledge_base_stale",
                    )
                else:
                    kb = self._build_and_publish(agent, fingerprint)
            self._kb_cache[fingerprint] = kb
            return kb

    def build(self, agent: str) -> KnowledgeBase:
        """Reconstrói e publica a KB do agente, mesmo que esteja em dia.

        Args:
            agent: Nome do agente.

        Returns:
            KB recém-publicada.
        """
        fingerprint = self.fingerprint(agent)
        with self._lock:
            kb = self._build_and_publish(agent, fingerprint)
            self._kb_cache[fingerprint] = kb
            return kb

    def build_all(self) -> list[KnowledgeBase]:
        """Reconstrói e publica a KB de todos os agentes configurados.

        Returns:
            KBs publicadas, na ordem dos agentes na configuração.
        """
        return [self.build(agent) for agent in self._settings.agents]

    def retriever(self, agent: str) -> HybridRetriever:
        """Busca indexada sobre a KB do agente (reaproveitada enquanto a KB não muda).

        Args:
            agent: Nome do agente.

        Returns:
            Retriever híbrido pronto para consultas.
        """
        kb = self.get(agent)
        key = (kb.fingerprint, self._settings.retrieval.model_dump_json())
        with self._lock:
            index = self._index_cache.get(key)
            if index is None:
                index = HybridRetriever(kb, self._normalizer, self._settings.retrieval)
                self._index_cache[key] = index
            return index

    def describe(self, agent: str) -> dict[str, Any]:
        """Resumo da KB para o painel: catálogo, versão, origem e situação.

        Args:
            agent: Nome do agente.

        Returns:
            Dicionário serializável em JSON.
        """
        kb = self.get(agent)
        return {
            "agent": agent,
            "catalog": kb.catalog,
            "version": kb.version,
            "built_at": kb.built_at.isoformat() if kb.built_at else None,
            "builder": kb.builder,
            "fingerprint": kb.fingerprint[:12],
            "source": kb.source.model_dump() if kb.source else None,
            "items": len(kb.items),
            "curated": sum(item.enrichment == "curated" for item in kb.items),
            "up_to_date": self.status(agent).up_to_date,
        }

    def _kb_path(self, agent: str) -> Path:
        """Caminho do JSON publicado da KB do agente.

        Args:
            agent: Nome do agente.

        Returns:
            Caminho em `paths.knowledge_base_dir`.
        """
        return self._settings.paths.knowledge_base_dir / self._settings.agents[agent].knowledge_base

    def _build_and_publish(self, agent: str, fingerprint: str) -> KnowledgeBase:
        """Lê a base de origem, roda o Knowledge Builder e grava a KB.

        Args:
            agent: Nome do agente.
            fingerprint: Impressão digital atual.

        Returns:
            KB publicada.
        """
        agent_settings = self._settings.agents[agent]
        kb_settings = self._settings.knowledge_builder
        source_path = self._settings.paths.sources_dir / agent_settings.source
        items = SourceCatalogLoader().load(source_path)
        builder = KnowledgeBuilder(
            BuilderRules.from_toml(kb_settings.rules_file),
            load_curated_enrichment(kb_settings.curated_enrichment),
            self._normalizer,
        )
        try:
            relative = source_path.relative_to(PROJECT_ROOT).as_posix()
        except ValueError:
            relative = str(source_path)
        kb = builder.build(
            agent=agent,
            catalog=agent_settings.catalog,
            items=items,
            source=SourceInfo(file=relative, sha256=file_sha256(source_path), items=len(items)),
            fingerprint=fingerprint,
        )
        kb.to_json(self._kb_path(agent))
        logger.info(
            "KB de {agent} publicada em {path}",
            agent=agent,
            path=str(self._kb_path(agent)),
            event="knowledge_base_published",
        )
        return kb

    @classmethod
    def clear_cache(cls) -> None:
        """Descarta KBs e índices em memória (testes)."""
        with cls._lock:
            cls._kb_cache.clear()
            cls._index_cache.clear()
