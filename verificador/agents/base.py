"""Contrato dos agentes e base comum dos agentes de match contextual.

Fluxo de cada agente (como na arquitetura do Verificador):

1. **Busca**: recupera da KB do agente os top-k candidatos para o item
   (`knowledge.retrieval`).
2. **Regras do catálogo**: avalia cada candidato com as regras da KB (unidade
   incompatível, "não confundir com", dimensão) e um score léxico. Servem de evidência
   para o painel e para ordenar os candidatos.
3. **Decisão**: um `MatchDecider` escolhe o top 1 e aplica o limiar: o LLM configurado
   (Anthropic, OpenAI, Google, IARA ou StackSpot).

- `MatchAgent` é o Protocol que o orquestrador conhece.
- `CatalogMatchAgent` é a base dos três agentes (Material Banco, NLPU Pricing, LPU).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from typing import ClassVar, Protocol, runtime_checkable

from loguru import logger

from verificador.agents.prompts import PromptBuilder, RenderedPrompt
from verificador.config import AgentSettings, MatchingSettings
from verificador.knowledge import CatalogItem, KnowledgeBase, RetrievedCandidate, Retriever
from verificador.knowledge.text import TextNormalizer
from verificador.models.schemas import AgentResponse, BudgetItem, CandidateType


@runtime_checkable
class MatchAgent(Protocol):
    """Interface mínima de um agente de match contextual."""

    @property
    def name(self) -> str:
        """Identificador estável do agente (ex.: `material_banco`)."""
        ...

    @property
    def candidate_type(self) -> CandidateType:
        """Tipo de candidato que o agente devolve quando encontra equivalência."""
        ...

    def match(self, item: BudgetItem) -> AgentResponse:
        """Busca o melhor candidato para o item no catálogo do agente.

        Args:
            item: Item de orçamento a ser comparado com o catálogo.

        Returns:
            Resposta FOUND com o candidato, NOT_FOUND quando nada passa do limiar,
            ou ERROR em caso de falha técnica.
        """
        ...


@dataclass(frozen=True, slots=True)
class CandidateEvaluation:
    """Candidato recuperado da KB, avaliado pelas regras do catálogo.

    Attributes:
        retrieval: Candidato como veio da busca (posição e scores da busca).
        score: Score léxico das regras (Dice + cobertura), entre 0 e 1.
        rule: Regra que gerou o score (texto para justificativa).
        discard_reason: Motivo do descarte pelas regras, ou None.
    """

    retrieval: RetrievedCandidate
    score: float
    rule: str
    discard_reason: str | None = None

    @property
    def reference(self) -> CatalogItem:
        """Item da KB avaliado."""
        return self.retrieval.item

    @property
    def is_valid(self) -> bool:
        """Candidato não descartado por nenhuma regra."""
        return self.discard_reason is None


class MatchDecider(Protocol):
    """Quem decide o top 1 entre os candidatos recuperados (o LLM do agente)."""

    model: str

    def decide(
        self,
        agent: CatalogMatchAgent,
        item: BudgetItem,
        evaluations: Sequence[CandidateEvaluation],
    ) -> AgentResponse:
        """Escolhe o candidato (ou nenhum) e aplica o limiar do agente.

        Args:
            agent: Agente que recuperou e avaliou os candidatos.
            item: Item de orçamento.
            evaluations: Candidatos recuperados, avaliados pelas regras, na ordem da busca.

        Returns:
            Resposta do agente (FOUND, NOT_FOUND ou ERROR).
        """
        ...


def format_decimal(value: float) -> str:
    """Formata número com duas casas e vírgula decimal (padrão pt-BR).

    Args:
        value: Número a formatar.

    Returns:
        Texto formatado (ex.: `0.8` -> `"0,80"`).
    """
    return f"{value:.2f}".replace(".", ",")


class CatalogMatchAgent(ABC):
    """Agente de match contextual sobre a KB de um catálogo.

    Subclasses definem `name`, `candidate_type` e o detalhe do catálogo que entra na
    justificativa (`reference_detail`). Busca, regras e prompt são comuns; a decisão
    vem do `MatchDecider` injetado.
    """

    name: ClassVar[str]
    candidate_type: ClassVar[CandidateType]

    def __init__(
        self,
        settings: AgentSettings,
        retriever: Retriever,
        normalizer: TextNormalizer,
        matching: MatchingSettings,
        prompt_builder: PromptBuilder,
        decider: MatchDecider,
        top_k: int,
    ) -> None:
        """Guarda as dependências do agente.

        Args:
            settings: Parâmetros do agente (nome de exibição, limiar, catálogo e modelo).
            retriever: Busca de candidatos na KB do agente.
            normalizer: Normalizador de textos e unidades.
            matching: Pesos e casas decimais do score léxico.
            prompt_builder: Montador do prompt do agente.
            decider: Quem decide o top 1 (regras do mock ou LLM).
            top_k: Quantidade de candidatos recuperados por item.
        """
        self._settings = settings
        self._retriever = retriever
        self._normalizer = normalizer
        self._matching = matching
        self._prompt_builder = prompt_builder
        self._decider = decider
        self._top_k = top_k

    # -- Propriedades ------------------------------------------------------------------

    @property
    def display_name(self) -> str:
        """Nome do agente para exibição e justificativas."""
        return self._settings.display_name

    @property
    def threshold(self) -> float:
        """Limiar mínimo de score para aceitar o top 1."""
        return self._settings.threshold

    @property
    def catalog_name(self) -> str:
        """Nome do catálogo consultado."""
        return self._settings.catalog

    @property
    def knowledge_base(self) -> KnowledgeBase:
        """KB indexada pela busca do agente."""
        return self._retriever.knowledge_base

    @property
    def top_k(self) -> int:
        """Quantidade de candidatos recuperados por item."""
        return self._top_k

    @property
    def decider(self) -> MatchDecider:
        """Decisor em uso (o LLM do agente)."""
        return self._decider

    # -- API pública -------------------------------------------------------------------

    def retrieve(self, item: BudgetItem) -> list[RetrievedCandidate]:
        """Candidatos da KB para o item (top-k da busca híbrida).

        Args:
            item: Item de orçamento.

        Returns:
            Candidatos do melhor para o pior.
        """
        return self._retriever.search(item.item_name, self._top_k)

    def evaluate_candidates(self, item: BudgetItem) -> list[CandidateEvaluation]:
        """Recupera os candidatos e aplica as regras do catálogo a cada um.

        Args:
            item: Item de orçamento.

        Returns:
            Avaliações na ordem da busca.
        """
        tokens = self._normalizer.tokenize(item.item_name)
        return [self._evaluate(item, tokens, c) for c in self.retrieve(item)]

    def build_prompt(
        self, item: BudgetItem, evaluations: Sequence[CandidateEvaluation] | None = None
    ) -> RenderedPrompt:
        """Prompt em pt-BR com o item e os candidatos recuperados da KB.

        Args:
            item: Item de orçamento.
            evaluations: Candidatos já avaliados; None recupera de novo.

        Returns:
            Prompts de sistema e de usuário preenchidos.
        """
        if evaluations is None:
            evaluations = self.evaluate_candidates(item)
        return self._prompt_builder.build(
            item=item,
            agent_name=self.display_name,
            catalog=self.catalog_name,
            candidate_type=self.candidate_type,
            threshold=self.threshold,
            candidates=[e.reference for e in evaluations],
            top_k=self._top_k,
        )

    def match(self, item: BudgetItem) -> AgentResponse:
        """Recupera, avalia e deixa o decisor escolher o top 1.

        Args:
            item: Item de orçamento a ser comparado com o catálogo.

        Returns:
            Resposta do decisor (FOUND, NOT_FOUND ou ERROR).

        Raises:
            ProviderError: Falha técnica do LLM (o orquestrador a converte em ERROR).
        """
        evaluations = self.evaluate_candidates(item)
        logger.debug(
            "    {agent}: {count} candidatos recuperados da KB ({codes})",
            agent=self.display_name,
            count=len(evaluations),
            codes=", ".join(e.reference.code for e in evaluations[:5])
            + ("…" if len(evaluations) > 5 else ""),
            item_id=item.item_id,
            event="candidates_retrieved",
        )
        return self._decider.decide(self, item, evaluations)

    def ranked(self, evaluations: Sequence[CandidateEvaluation]) -> list[CandidateEvaluation]:
        """Válidos por score decrescente (desempate pelo código), depois os descartados.

        Args:
            evaluations: Candidatos avaliados.

        Returns:
            Avaliações reordenadas para a decisão por regras.
        """
        valid = sorted(
            (e for e in evaluations if e.is_valid), key=lambda e: (-e.score, e.reference.code)
        )
        return valid + [e for e in evaluations if not e.is_valid]

    def shares_terms(self, item: BudgetItem, reference: CatalogItem) -> bool:
        """Verdadeiro se o item tem algum termo em comum com o nome ou os sinônimos.

        Args:
            item: Item de orçamento.
            reference: Item da KB.

        Returns:
            True se houver ao menos um token em comum.
        """
        tokens = self._normalizer.tokenize(item.item_name)
        texts = (reference.technical_name, *reference.synonyms)
        return any(tokens & self._normalizer.tokenize(text) for text in texts)

    @abstractmethod
    def reference_detail(self, reference: CatalogItem) -> str:
        """Informação específica do catálogo que entra na justificativa do FOUND.

        Args:
            reference: Item do catálogo aceito como candidato.

        Returns:
            Frase com o detalhe do catálogo (código, preço, fornecimento...).
        """

    # -- Regras do catálogo ------------------------------------------------------------

    def _evaluate(
        self, item: BudgetItem, item_tokens: frozenset[str], candidate: RetrievedCandidate
    ) -> CandidateEvaluation:
        """Aplica as regras de descarte e calcula o score léxico de um candidato.

        Args:
            item: Item de orçamento.
            item_tokens: Tokens normalizados do nome do item.
            candidate: Candidato recuperado da KB.

        Returns:
            Avaliação com score e regra aplicada, ou com o motivo do descarte.
        """
        discard_reason = self._discard_reason(item, item_tokens, candidate.item)
        if discard_reason is not None:
            return CandidateEvaluation(candidate, 0.0, "", discard_reason)
        score, rule = self._score(item, item_tokens, candidate.item)
        return CandidateEvaluation(candidate, score, rule)

    def _discard_reason(
        self, item: BudgetItem, item_tokens: frozenset[str], reference: CatalogItem
    ) -> str | None:
        """Motivo de descarte do candidato, ou None se ele seguir na disputa.

        Args:
            item: Item de orçamento.
            item_tokens: Tokens normalizados do nome do item.
            reference: Item do catálogo avaliado.

        Returns:
            Texto com o motivo do descarte (unidade, "não confundir com" ou dimensão),
            ou None se nenhuma regra descartar o candidato.
        """
        if item.unit and reference.compatible_units:
            unit = self._normalizer.normalize_unit(item.unit)
            compatible = {self._normalizer.normalize_unit(u) for u in reference.compatible_units}
            if unit not in compatible:
                return f"unidade {item.unit} incompatível"

        for term in reference.do_not_confuse_with:
            if self._normalizer.contains_phrase(item_tokens, term):
                return f"regra 'não confundir com: {term}'"

        if reference.dimension_sensitive and reference.dimensions:
            required = {
                self._normalizer.normalize(d).replace(" ", "") for d in reference.dimensions
            }
            item_dimensions = {t for t in item_tokens if any(ch.isdigit() for ch in t)}
            # Só descarta quando o item informa dimensões e elas não batem.
            if item_dimensions and not required <= item_dimensions:
                return f"sensível à dimensão: exige {', '.join(reference.dimensions)}"
        return None

    def _score(
        self, item: BudgetItem, item_tokens: frozenset[str], reference: CatalogItem
    ) -> tuple[float, str]:
        """Melhor score léxico entre o nome técnico e os sinônimos da referência.

        1,0 para nome igual ao nome técnico ou a um sinônimo; senão, média ponderada
        entre o coeficiente de Dice e a cobertura dos termos da referência.

        Args:
            item: Item de orçamento.
            item_tokens: Tokens normalizados do nome do item.
            reference: Item do catálogo avaliado.

        Returns:
            (score, regra que o gerou); (0.0, "sem termos em comum") se nada casar.
        """
        item_normalized = self._normalizer.normalize(item.item_name)
        sources = [("nome técnico", reference.technical_name)] + [
            ("sinônimo", synonym) for synonym in reference.synonyms
        ]
        best: tuple[float, str] = (0.0, "sem termos em comum")
        for origin, text in sources:
            if item_normalized == self._normalizer.normalize(text):
                return 1.0, f"correspondência exata com {origin} '{text}'"
            reference_tokens = self._normalizer.tokenize(text)
            common = item_tokens & reference_tokens
            if not common:
                continue
            dice = 2 * len(common) / (len(item_tokens) + len(reference_tokens))
            coverage = len(common) / len(reference_tokens)
            score = round(
                self._matching.dice_weight * dice + self._matching.coverage_weight * coverage,
                self._matching.score_decimals,
            )
            if score > best[0]:
                terms = ", ".join(sorted(common))
                best = (score, f"similaridade de termos com {origin} '{text}' (em comum: {terms})")
        return best
