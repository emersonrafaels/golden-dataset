"""Bases de itens, Knowledge Builder (mock), KBs publicadas e busca de candidatos."""

from verificador.knowledge.builder import BUILDER_VERSION, BuilderRules, KnowledgeBuilder
from verificador.knowledge.models import CatalogItem, KnowledgeBase, SourceInfo, SourceItem
from verificador.knowledge.repository import KnowledgeBaseRepository, KnowledgeBaseStatus
from verificador.knowledge.retrieval import (
    Bm25Index,
    HashingEmbedder,
    HybridRetriever,
    RetrievedCandidate,
    Retriever,
)
from verificador.knowledge.sources import SourceCatalogLoader, SourceValidationError
from verificador.knowledge.text import TextNormalizer

__all__ = [
    "BUILDER_VERSION",
    "Bm25Index",
    "BuilderRules",
    "CatalogItem",
    "HashingEmbedder",
    "HybridRetriever",
    "KnowledgeBase",
    "KnowledgeBaseRepository",
    "KnowledgeBaseStatus",
    "KnowledgeBuilder",
    "RetrievedCandidate",
    "Retriever",
    "SourceCatalogLoader",
    "SourceInfo",
    "SourceItem",
    "SourceValidationError",
    "TextNormalizer",
]
