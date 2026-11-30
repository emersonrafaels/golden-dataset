"""Testes das bases de origem, do Knowledge Builder mock, da busca e do repositório de KBs."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from verificador.config import AppSettings
from verificador.knowledge import (
    HybridRetriever,
    KnowledgeBaseRepository,
    SourceCatalogLoader,
    SourceValidationError,
)


@pytest.fixture
def isolated(settings: AppSettings, tmp_path: Path) -> AppSettings:
    """Configuração com cópia das bases de origem e KBs numa pasta temporária."""
    sources = tmp_path / "sources"
    shutil.copytree(settings.paths.sources_dir, sources)
    KnowledgeBaseRepository.clear_cache()
    return settings.with_overrides(
        paths={"sources_dir": sources, "knowledge_base_dir": tmp_path / "kb"}
    )


class TestSources:
    def test_loads_source_with_metadata(self, settings: AppSettings) -> None:
        items = SourceCatalogLoader().load(settings.paths.sources_dir / "lpu_items.csv")
        drywall = next(i for i in items if i.code == "LPU-0201")
        assert drywall.technical_name == "Parede drywall"
        assert drywall.metadata["lpu_code"] == "LPU-CIV-0201"
        assert drywall.metadata["price_southeast"] == 138.0

    def test_rejects_duplicated_code(self, tmp_path: Path) -> None:
        path = tmp_path / "base.csv"
        path.write_text("code,technical_name,unit\nA,x,UN\nA,y,UN\n", encoding="utf-8")
        with pytest.raises(SourceValidationError, match="duplicado"):
            SourceCatalogLoader().load(path)


class TestKnowledgeBuilder:
    def test_curated_items_keep_llm_enrichment(self, isolated: AppSettings) -> None:
        kb = KnowledgeBaseRepository(isolated).get("lpu")
        drywall = next(i for i in kb.items if i.code == "LPU-0201")
        assert drywall.enrichment == "curated"
        assert "parede removível" in drywall.synonyms
        assert kb.source is not None and kb.source.items == len(kb.items)

    def test_rules_enrich_uncurated_items(self, isolated: AppSettings) -> None:
        kb = KnowledgeBaseRepository(isolated).get("lpu")
        bucket = next(i for i in kb.items if i.code == "LPU-0303")
        assert bucket.enrichment == "rules"
        assert bucket.technical_intent == "locação de equipamento"
        assert "aluguel de caçamba para entulho 5 m³" in bucket.synonyms
        assert bucket.dimension_sensitive and "5" in bucket.dimensions

    def test_siblings_become_do_not_confuse(self, isolated: AppSettings) -> None:
        kb = KnowledgeBaseRepository(isolated).get("nlpu_pricing")
        switch = next(i for i in kb.items if i.code == "NP-008")  # interruptor simples
        assert "Interruptor paralelo 10A" in switch.do_not_confuse_with


class TestRepository:
    def test_rebuilds_when_source_changes(self, isolated: AppSettings) -> None:
        repo = KnowledgeBaseRepository(isolated)
        first = repo.get("material_banco")
        assert repo.status("material_banco").up_to_date

        source = isolated.paths.sources_dir / "material_banco_items.csv"
        with source.open("a", encoding="utf-8") as file:
            file.write("MB-999,Cofre eletrônico de parede,UN,fornecido pelo banco (teste)\n")
        assert not repo.status("material_banco").up_to_date

        second = repo.get("material_banco")
        assert len(second.items) == len(first.items) + 1
        assert second.fingerprint != first.fingerprint
        assert repo.status("material_banco").up_to_date

    def test_fingerprint_is_stable(self, isolated: AppSettings) -> None:
        repo = KnowledgeBaseRepository(isolated)
        assert repo.fingerprint("lpu") == repo.fingerprint("lpu")


class TestRetrieval:
    def _retriever(self, settings: AppSettings, agent: str) -> HybridRetriever:
        return KnowledgeBaseRepository(settings).retriever(agent)

    def test_synonym_brings_the_equivalent_first(self, settings: AppSettings) -> None:
        results = self._retriever(settings, "lpu").search("Parede removível", 3)
        assert results[0].item.code == "LPU-0201"
        assert results[0].lexical_rank == 1

    def test_tolerates_missing_accents(self, settings: AppSettings) -> None:
        results = self._retriever(settings, "lpu").search("aluguel de cacamba entulho", 3)
        assert results[0].item.code == "LPU-0303"

    def test_noise_without_common_terms_is_dropped(self, settings: AppSettings) -> None:
        assert self._retriever(settings, "nlpu_pricing").search("Parede removível", 5) == []

    def test_scores_are_normalized_and_ranked(self, settings: AppSettings) -> None:
        results = self._retriever(settings, "material_banco").search("câmera bullet", 5)
        assert [r.rank for r in results] == list(range(1, len(results) + 1))
        assert all(0 < r.score <= 1 for r in results)
        assert results[0].item.code == "MB-007"
