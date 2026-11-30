"""Normalização textual simples e determinística, compartilhada por builder, busca e agentes."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

from verificador.config import MatchingSettings


class TextNormalizer:
    """Normaliza textos e unidades conforme as regras de `[matching]` do TOML.

    Attributes:
        stopwords: Palavras ignoradas na tokenização, já normalizadas.
    """

    _NON_ALNUM = re.compile(r"[^a-z0-9]+")

    def __init__(self, stopwords: Iterable[str], unit_aliases: dict[str, str]) -> None:
        """Pré-normaliza as stopwords e as chaves dos apelidos de unidade.

        Args:
            stopwords: Palavras ignoradas na tokenização.
            unit_aliases: Mapa de grafias de unidade para a forma canônica
                (ex.: `{"m²": "m2"}`).
        """
        self.stopwords = frozenset(self.normalize(word) for word in stopwords)
        self._unit_aliases = {
            self.normalize(k).replace(" ", ""): v for k, v in unit_aliases.items()
        }

    @classmethod
    def from_settings(cls, settings: MatchingSettings) -> TextNormalizer:
        """Cria o normalizador a partir da configuração validada.

        Args:
            settings: Seção `[matching]` da configuração.

        Returns:
            Normalizador com as stopwords e os apelidos de unidade configurados.
        """
        return cls(settings.stopwords, settings.unit_aliases)

    @classmethod
    def normalize(cls, text: str) -> str:
        """Minúsculas, sem acentos, sem pontuação e com espaços simples.

        Args:
            text: Texto livre.

        Returns:
            Texto normalizado (ex.: `"Tubo PVC, 25mm"` -> `"tubo pvc 25mm"`).
        """
        decomposed = unicodedata.normalize("NFKD", text.lower())
        without_accents = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
        return " ".join(cls._NON_ALNUM.sub(" ", without_accents).split())

    def words(self, text: str) -> list[str]:
        """Tokens relevantes na ordem do texto, com repetição (usado pelo BM25).

        Remove stopwords e letras isoladas; números ficam.

        Args:
            text: Texto livre.

        Returns:
            Lista de tokens normalizados.
        """
        return [
            token
            for token in self.normalize(text).split()
            if token not in self.stopwords and (len(token) > 1 or token.isdigit())
        ]

    def tokenize(self, text: str) -> frozenset[str]:
        """Conjunto de tokens relevantes (sem repetição), usado pelas regras de match.

        Args:
            text: Texto livre.

        Returns:
            Conjunto de tokens normalizados.
        """
        return frozenset(self.words(text))

    def normalize_unit(self, unit: str) -> str:
        """Converte a unidade para a forma canônica (ex.: `M²` -> `m2`).

        Args:
            unit: Unidade como veio do dataset ou do catálogo.

        Returns:
            Unidade canônica; sem apelido configurado, a própria unidade normalizada.
        """
        key = self.normalize(unit).replace(" ", "")
        return self._unit_aliases.get(key, key)

    def contains_phrase(self, tokens: frozenset[str], phrase: str) -> bool:
        """Verdadeiro quando todos os termos da frase estão entre os tokens.

        Args:
            tokens: Tokens já normalizados do texto onde a frase é procurada.
            phrase: Frase livre, tokenizada com as mesmas regras.

        Returns:
            True se a frase tiver ao menos um token e todos estiverem em `tokens`.
        """
        phrase_tokens = self.tokenize(phrase)
        return bool(phrase_tokens) and phrase_tokens <= tokens
