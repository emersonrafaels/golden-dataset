"""Busca de candidatos na KB de um agente (retrieval híbrido, sem serviço externo).

Na arquitetura alvo, a KB é vetorizada pelos embeddings da IARA e o agente busca
nela os candidatos. Enquanto isso não está disponível, a busca roda localmente:

- **léxica (BM25)** sobre nome técnico, sinônimos, palavras-chave, query contextual
  e aplicações típicas: acerta quando o orçamento usa os mesmos termos da KB;
- **"semântica" fake**: embedding por hashing de n-gramas de caracteres (tolerante a
  grafia, plural, abreviação), no lugar dos embeddings reais;
- **fusão por Reciprocal Rank Fusion (RRF)**, que combina as duas listas pelo rank.

O contrato (`Retriever.search`) não muda quando a busca for trocada pela KB da IARA.
"""

from __future__ import annotations

import math
import zlib
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

import numpy as np

from verificador.config import RetrievalSettings
from verificador.knowledge.models import CatalogItem, KnowledgeBase
from verificador.knowledge.text import TextNormalizer


@dataclass(frozen=True, slots=True)
class RetrievedCandidate:
    """Candidato recuperado da KB, com a posição e os scores de cada busca.

    Attributes:
        item: Item da KB.
        rank: Posição na lista fundida (1 = melhor).
        score: Score RRF normalizado entre 0 e 1 (1 = primeiro nas duas buscas).
        lexical_score: Score BM25 (0 quando não há termo em comum).
        semantic_score: Similaridade de cosseno do embedding fake, entre -1 e 1.
        lexical_rank: Posição na busca BM25, ou None sem termo em comum.
        semantic_rank: Posição na busca por embedding.
    """

    item: CatalogItem
    rank: int
    score: float
    lexical_score: float
    semantic_score: float
    lexical_rank: int | None
    semantic_rank: int


@runtime_checkable
class Retriever(Protocol):
    """Contrato da busca de candidatos que o agente de match conhece.

    Attributes:
        knowledge_base: KB consultada pela busca.
    """

    knowledge_base: KnowledgeBase

    def search(self, query: str, top_k: int | None = None) -> list[RetrievedCandidate]:
        """Busca os candidatos mais parecidos com o texto do item.

        Args:
            query: Descrição do item do orçamento.
            top_k: Quantidade de candidatos; None usa o padrão configurado.

        Returns:
            Candidatos do melhor para o pior.
        """
        ...


class HashingEmbedder:
    """Embedding fake: n-gramas de caracteres e palavras projetados por hashing.

    Não captura sinônimos de verdade (isso vem da KB enriquecida), mas aproxima
    grafias parecidas (ex.: "eletroduto"/"eletrodutos", "cat6"/"cat 6").
    """

    def __init__(self, normalizer: TextNormalizer, dim: int, ngram_min: int, ngram_max: int):
        """Guarda o normalizador e os parâmetros do vetor.

        Args:
            normalizer: Normalizador de textos.
            dim: Dimensão do vetor.
            ngram_min: Menor tamanho de n-grama de caracteres.
            ngram_max: Maior tamanho de n-grama de caracteres.
        """
        self._normalizer = normalizer
        self._dim = dim
        self._ngrams = range(ngram_min, ngram_max + 1)

    def embed(self, text: str) -> np.ndarray:
        """Vetor L2-normalizado do texto (vetor nulo para texto vazio).

        Args:
            text: Texto livre.

        Returns:
            Vetor `float32` de dimensão `dim`.
        """
        vector = np.zeros(self._dim, dtype=np.float32)
        words = self._normalizer.words(text)
        features: Counter[str] = Counter(f"w:{w}" for w in words)
        for word in words:
            padded = f" {word} "
            for n in self._ngrams:
                features.update(padded[i : i + n] for i in range(max(1, len(padded) - n + 1)))
        for feature, count in features.items():
            h = zlib.crc32(feature.encode("utf-8"))
            sign = 1.0 if (h >> 16) & 1 else -1.0
            vector[h % self._dim] += sign * (1.0 + math.log(count))
        norm = float(np.linalg.norm(vector))
        return vector / norm if norm else vector

    def embed_many(self, texts: Sequence[str]) -> np.ndarray:
        """Matriz com um vetor por texto.

        Args:
            texts: Textos livres.

        Returns:
            Matriz `len(texts) x dim`.
        """
        return np.vstack([self.embed(t) for t in texts]) if texts else np.zeros((0, self._dim))


class Bm25Index:
    """Índice BM25 (Okapi) sobre documentos já tokenizados."""

    def __init__(self, documents: Sequence[Sequence[str]], k1: float, b: float):
        """Calcula frequências, tamanhos e IDF dos documentos.

        Args:
            documents: Tokens de cada documento.
            k1: Saturação da frequência do termo.
            b: Peso da normalização pelo tamanho do documento.
        """
        self._k1 = k1
        self._b = b
        self._tf = [Counter(doc) for doc in documents]
        self._len = np.array([len(doc) for doc in documents], dtype=np.float64)
        self._avg_len = float(self._len.mean()) if len(documents) else 0.0
        df: Counter[str] = Counter(term for doc in documents for term in set(doc))
        n = len(documents)
        self._idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query: Sequence[str]) -> np.ndarray:
        """Score BM25 de cada documento para a consulta.

        Args:
            query: Tokens da consulta.

        Returns:
            Vetor com um score por documento (0 sem termo em comum).
        """
        result = np.zeros(len(self._tf), dtype=np.float64)
        if not self._avg_len:
            return result
        norm = self._k1 * (1 - self._b + self._b * self._len / self._avg_len)
        for term in set(query):
            idf = self._idf.get(term)
            if idf is None:
                continue
            tf = np.array([doc.get(term, 0) for doc in self._tf], dtype=np.float64)
            result += idf * tf * (self._k1 + 1) / (tf + norm)
        return result


class HybridRetriever:
    """Busca híbrida (BM25 + embedding fake, fundidos por RRF) sobre uma KB.

    Attributes:
        knowledge_base: KB indexada.
    """

    def __init__(
        self, knowledge_base: KnowledgeBase, normalizer: TextNormalizer, settings: RetrievalSettings
    ) -> None:
        """Indexa a KB: tokens para o BM25 e vetores para a busca por embedding.

        Args:
            knowledge_base: KB do agente.
            normalizer: Normalizador de textos.
            settings: Parâmetros da busca (top-k, BM25, embedding, RRF).
        """
        self.knowledge_base = knowledge_base
        self._items = knowledge_base.items
        self._normalizer = normalizer
        self._settings = settings
        self._bm25 = Bm25Index(
            [normalizer.words(self.lexical_text(i)) for i in self._items],
            k1=settings.bm25_k1,
            b=settings.bm25_b,
        )
        self._embedder = HashingEmbedder(
            normalizer, settings.embedding_dim, settings.char_ngram_min, settings.char_ngram_max
        )
        self._vectors = self._embedder.embed_many([self.semantic_text(i) for i in self._items])

    @staticmethod
    def lexical_text(item: CatalogItem) -> str:
        """Texto indexado no BM25: nome e sinônimos pesam em dobro.

        Args:
            item: Item da KB.

        Returns:
            Texto do documento.
        """
        strong = " ".join([item.technical_name, *item.synonyms])
        weak = " ".join([*item.keywords, item.contextual_query, *item.typical_applications])
        return f"{strong} {strong} {weak}"

    @staticmethod
    def semantic_text(item: CatalogItem) -> str:
        """Texto vetorizado pelo embedding: nome, sinônimos e query contextual.

        Args:
            item: Item da KB.

        Returns:
            Texto do documento.
        """
        return " ".join([item.technical_name, *item.synonyms, item.contextual_query])

    def search(self, query: str, top_k: int | None = None) -> list[RetrievedCandidate]:
        """Busca os candidatos mais parecidos com o texto do item.

        Args:
            query: Descrição do item do orçamento.
            top_k: Quantidade de candidatos; None usa `retrieval.top_k`.

        Returns:
            Até `top_k` candidatos, do melhor para o pior (desempate pelo código). Itens
            sem termo em comum e com cosseno abaixo de `min_semantic_score` ficam de fora.
        """
        k = top_k or self._settings.top_k
        lexical = self._bm25.scores(self._normalizer.words(query))
        semantic = self._vectors @ self._embedder.embed(query)
        lexical_rank = self._ranks(lexical, only_positive=True)
        semantic_rank = self._ranks(semantic, only_positive=False)

        s = self._settings
        best_possible = (s.lexical_weight + s.semantic_weight) / (s.rrf_k + 1)
        fused = []
        for i, item in enumerate(self._items):
            # Sem termo em comum, só entra se o embedding estiver acima do piso (evita ruído).
            if lexical_rank[i] is None and semantic[i] < s.min_semantic_score:
                continue
            rrf = s.semantic_weight / (s.rrf_k + semantic_rank[i])
            if lexical_rank[i] is not None:
                rrf += s.lexical_weight / (s.rrf_k + lexical_rank[i])
            fused.append((rrf, i, item))
        fused.sort(key=lambda t: (-t[0], t[2].code))

        return [
            RetrievedCandidate(
                item=item,
                rank=position,
                score=round(rrf / best_possible, 4),
                lexical_score=round(float(lexical[i]), 4),
                semantic_score=round(float(semantic[i]), 4),
                lexical_rank=lexical_rank[i],
                semantic_rank=semantic_rank[i] or 0,
            )
            for position, (rrf, i, item) in enumerate(fused[:k], start=1)
        ]

    def _ranks(self, scores: np.ndarray, *, only_positive: bool) -> list[int | None]:
        """Posição de cada documento numa lista de scores (1 = maior score).

        Args:
            scores: Score de cada documento.
            only_positive: Se True, documentos com score <= 0 ficam sem posição.

        Returns:
            Posição por documento (None quando excluído).
        """
        order = sorted(range(len(scores)), key=lambda i: (-scores[i], self._items[i].code))
        ranks: list[int | None] = [None] * len(scores)
        position = 0
        for i in order:
            if only_positive and scores[i] <= 0:
                continue
            position += 1
            ranks[i] = position
        return ranks
