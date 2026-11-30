"""Avaliação de um resultado do pipeline contra o gabarito (Golden Dataset).

Diferente das métricas operacionais, aqui há acurácia de verdade: cada item com
gabarito é conferido em três níveis (status, tipo de candidato e, quando o gabarito
informa, o candidato exato). O item passa só se todos os níveis conferidos baterem.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from verificador.agents.base import TextNormalizer
from verificador.golden.labels import GoldenLabel
from verificador.models.schemas import CandidateType, MatchStatus

OUTCOMES: tuple[str, ...] = (
    *(t.value for t in CandidateType),
    MatchStatus.NOT_FOUND.value,
    MatchStatus.ERROR.value,
)
FOUND_OUTCOMES = frozenset(t.value for t in CandidateType)


class Verdict(StrEnum):
    """Resultado da conferência de um item."""

    PASS = "PASS"
    FAIL = "FAIL"
    ERROR = "ERROR"
    UNLABELED = "UNLABELED"


class ItemEvaluation(BaseModel):
    """Conferência de um item do resultado com o seu rótulo."""

    model_config = ConfigDict(frozen=True)

    item_id: str
    item_name: str
    verdict: Verdict
    expected_outcome: str | None = None
    expected_candidate: str | None = None
    actual_outcome: str
    actual_candidate: str | None = None
    actual_score: float | None = None
    status_ok: bool | None = None
    type_ok: bool | None = None
    candidate_ok: bool | None = Field(
        default=None, description="None quando o gabarito não informa o candidato."
    )


class GoldenEvaluation(BaseModel):
    """Resumo da avaliação de uma execução contra o gabarito."""

    model_config = ConfigDict(frozen=True)

    total_results: int
    labeled: int
    passed: int
    failed: int
    errors: int
    accuracy: float | None = Field(description="Classe e candidato certos (resultado final).")
    status_accuracy: float | None
    type_accuracy: float | None = Field(
        description="Classe predita igual à real, sem olhar o candidato (erro técnico = errado)."
    )
    candidate_accuracy: float | None
    found_precision: float | None = Field(
        description="Dos itens que o pipeline encontrou, fração com a classe certa."
    )
    found_recall: float | None = Field(
        description="Dos itens com equivalente no gabarito, fração encontrada com a classe certa."
    )
    f1: float | None = Field(
        default=None, description="Média harmônica de precisão e recall dos encontrados."
    )
    specificity: float | None = Field(
        default=None,
        description="Dos itens sem equivalente no gabarito, fração que o pipeline não casou.",
    )
    mean_score_passed: float | None = Field(
        default=None, description="Confiança média dos itens que conferem com o gabarito."
    )
    mean_score_failed: float | None = Field(
        default=None, description="Confiança média dos itens que divergem do gabarito."
    )
    outcomes: list[str]
    confusion: dict[str, dict[str, int]] = Field(
        description="Matriz esperado -> obtido, só com itens rotulados."
    )
    items: list[ItemEvaluation]


def _ratio(numerator: int, denominator: int) -> float | None:
    """Divisão que devolve None quando não há base de cálculo.

    Args:
        numerator: Numerador.
        denominator: Denominador.

    Returns:
        A razão, ou None se o denominador for zero.
    """
    return numerator / denominator if denominator else None


def _mean(values: list[float]) -> float | None:
    """Média que devolve None quando a lista está vazia.

    Args:
        values: Valores numéricos.

    Returns:
        A média, ou None sem valores.
    """
    return sum(values) / len(values) if values else None


def _f1(precision: float | None, recall: float | None) -> float | None:
    """Média harmônica de precisão e recall.

    Args:
        precision: Precisão (None se não houver base).
        recall: Recall (None se não houver base).

    Returns:
        O F1; None se faltar precisão ou recall; 0 se as duas forem 0.
    """
    if precision is None or recall is None:
        return None
    total = precision + recall
    return 2 * precision * recall / total if total else 0.0


def outcome_of(status: str, candidate_type: str | None) -> str:
    """Desfecho resumido de uma linha de resultado.

    Args:
        status: STATUS da linha (FOUND, NOT_FOUND ou ERROR).
        candidate_type: TIPO_CANDIDATO da linha, quando houver.

    Returns:
        O tipo de candidato para FOUND; senão, o próprio status.
    """
    if status == MatchStatus.FOUND.value and candidate_type:
        return candidate_type
    return status


class GoldenEvaluator:
    """Confere linhas de resultado (formato de `InferenceRecord`) com o gabarito."""

    def evaluate(
        self, rows: Iterable[Mapping[str, Any]], labels: Mapping[str, GoldenLabel]
    ) -> GoldenEvaluation:
        """Avalia cada linha e agrega acurácias, precisão/recall de FOUND e confusão.

        Args:
            rows: Linhas do resultado, com as colunas item_id, item_name, status,
                candidate_type, candidate e score.
            labels: Gabarito indexado pelo ID do item.

        Returns:
            Avaliação da execução. Itens sem gabarito aparecem como UNLABELED e não
            entram nas taxas.
        """
        items = [self._evaluate_row(row, labels.get(str(row["item_id"]))) for row in rows]
        labeled = [i for i in items if i.verdict is not Verdict.UNLABELED]
        confusion = {e: dict.fromkeys(OUTCOMES, 0) for e in OUTCOMES if e != "ERROR"}
        for item in labeled:
            confusion[item.expected_outcome or ""][item.actual_outcome] += 1

        predicted_found = [i for i in labeled if i.actual_outcome in FOUND_OUTCOMES]
        expected_found = [i for i in labeled if i.expected_outcome in FOUND_OUTCOMES]
        expected_not_found = [
            i for i in labeled if i.expected_outcome == MatchStatus.NOT_FOUND.value
        ]
        with_candidate = [i for i in labeled if i.candidate_ok is not None]
        passed = sum(i.verdict is Verdict.PASS for i in labeled)

        # Métricas de classe: só a classe (catálogo ou "não encontrado") conta, não o
        # candidato. Erro técnico nunca é classe certa.
        def class_hits(group: list[ItemEvaluation]) -> int:
            return sum(i.actual_outcome == i.expected_outcome for i in group)

        precision = _ratio(class_hits(predicted_found), len(predicted_found))
        recall = _ratio(class_hits(expected_found), len(expected_found))
        scores = {
            verdict: [
                float(i.actual_score)
                for i in labeled
                if i.verdict is verdict and i.actual_score is not None
            ]
            for verdict in (Verdict.PASS, Verdict.FAIL)
        }

        return GoldenEvaluation(
            total_results=len(items),
            labeled=len(labeled),
            passed=passed,
            failed=sum(i.verdict is Verdict.FAIL for i in labeled),
            errors=sum(i.verdict is Verdict.ERROR for i in labeled),
            accuracy=_ratio(passed, len(labeled)),
            status_accuracy=_ratio(sum(bool(i.status_ok) for i in labeled), len(labeled)),
            type_accuracy=_ratio(class_hits(labeled), len(labeled)),
            candidate_accuracy=_ratio(
                sum(bool(i.candidate_ok) for i in with_candidate), len(with_candidate)
            ),
            found_precision=precision,
            found_recall=recall,
            f1=_f1(precision, recall),
            specificity=_ratio(class_hits(expected_not_found), len(expected_not_found)),
            mean_score_passed=_mean(scores[Verdict.PASS]),
            mean_score_failed=_mean(scores[Verdict.FAIL]),
            outcomes=list(OUTCOMES),
            confusion=confusion,
            items=items,
        )

    @staticmethod
    def _evaluate_row(row: Mapping[str, Any], label: GoldenLabel | None) -> ItemEvaluation:
        """Confere uma linha do resultado com o rótulo do item.

        Args:
            row: Linha do resultado.
            label: Rótulo do item, ou None se o item não estiver no gabarito.

        Returns:
            Conferência do item.
        """
        status = str(row["status"])
        candidate_type = row.get("candidate_type") or None
        candidate = row.get("candidate") or None
        score = row.get("score")
        base: dict[str, Any] = {
            "item_id": str(row["item_id"]),
            "item_name": str(row.get("item_name", "")),
            "actual_outcome": outcome_of(status, candidate_type),
            "actual_candidate": candidate,
            "actual_score": float(score) if score is not None else None,
        }
        if label is None:
            return ItemEvaluation(verdict=Verdict.UNLABELED, **base)

        expected_type = (
            label.expected_candidate_type.value if label.expected_candidate_type else None
        )
        status_ok = status == label.expected_status.value
        type_ok = (candidate_type or None) == expected_type
        candidate_ok: bool | None = None
        if label.expected_candidate is not None:
            candidate_ok = candidate is not None and TextNormalizer.normalize(
                candidate
            ) == TextNormalizer.normalize(label.expected_candidate)

        if status == MatchStatus.ERROR.value:
            verdict = Verdict.ERROR
        elif status_ok and type_ok and candidate_ok is not False:
            verdict = Verdict.PASS
        else:
            verdict = Verdict.FAIL
        return ItemEvaluation(
            verdict=verdict,
            expected_outcome=label.expected_outcome,
            expected_candidate=label.expected_candidate,
            status_ok=status_ok,
            type_ok=type_ok,
            candidate_ok=candidate_ok,
            **base,
        )
