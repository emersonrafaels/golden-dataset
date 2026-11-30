"""Testes do gabarito (Golden Dataset) e da avaliação contra ele."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from verificador.golden import GoldenDatasetStore, GoldenEvaluator, GoldenLabel, Verdict
from verificador.models.schemas import CandidateType, MatchStatus


def _label(item_id: str, status: str, kind: str | None = None, candidate: str | None = None):
    return GoldenLabel(
        item_id=item_id,
        item_name=f"item {item_id}",
        expected_status=MatchStatus(status),
        expected_candidate_type=CandidateType(kind) if kind else None,
        expected_candidate=candidate,
    )


def _row(item_id: str, status: str, kind: str | None = None, candidate: str | None = None):
    return {
        "item_id": item_id,
        "item_name": f"item {item_id}",
        "status": status,
        "candidate_type": kind,
        "candidate": candidate,
        "score": 0.9 if candidate else None,
    }


class TestGoldenLabel:
    def test_found_requires_candidate_type(self) -> None:
        with pytest.raises(ValidationError, match="exige expected_candidate_type"):
            _label("1", "FOUND")

    def test_not_found_rejects_type(self) -> None:
        with pytest.raises(ValidationError, match="não aceita tipo"):
            _label("1", "NOT_FOUND", "LPU")

    def test_error_is_not_an_expected_outcome(self) -> None:
        with pytest.raises(ValidationError, match="ERROR não é desfecho esperado"):
            _label("1", "ERROR")

    def test_blank_csv_fields_become_none(self) -> None:
        label = GoldenLabel.model_validate(
            {
                "item_id": "1",
                "item_name": "x",
                "unit": "",
                "expected_status": "NOT_FOUND",
                "expected_candidate_type": " ",
                "expected_candidate": "",
                "notes": "",
                "updated_at": "",
            }
        )
        assert label.unit is None
        assert label.expected_candidate_type is None
        assert label.expected_outcome == "NOT_FOUND"


class TestGoldenDatasetStore:
    def test_missing_file_is_empty(self, tmp_path: Path) -> None:
        assert GoldenDatasetStore(tmp_path / "nao_existe.csv").load() == []

    def test_upsert_round_trip_and_delete(self, tmp_path: Path) -> None:
        store = GoldenDatasetStore(tmp_path / "golden" / "golden_labels.csv")
        store.upsert(_label("B", "FOUND", "LPU", 'Cabo "cat. 6"'))
        stored = store.upsert(_label("A", "NOT_FOUND"))

        assert stored.updated_at is not None
        labels = store.load()
        assert [lb.item_id for lb in labels] == ["A", "B"]  # ordenado por ID
        assert labels[1].expected_candidate == 'Cabo "cat. 6"'

        store.upsert(_label("A", "FOUND", "MATERIAL_BANCO"))
        assert store.by_id()["A"].expected_candidate_type is CandidateType.MATERIAL_BANCO
        assert store.delete("A") is True
        assert store.delete("A") is False
        assert list(store.by_id()) == ["B"]


class TestGoldenEvaluator:
    def test_verdicts_and_rates(self) -> None:
        labels = {
            "1": _label("1", "FOUND", "LPU", "cabo de rede utp cat. 6"),
            "2": _label("2", "FOUND", "LPU"),
            "3": _label("3", "NOT_FOUND"),
            "4": _label("4", "FOUND", "MATERIAL_BANCO"),
        }
        rows = [
            _row("1", "FOUND", "LPU", "Cabo de rede UTP cat. 6"),  # candidato normalizado
            _row("2", "FOUND", "NLPU_PRICING", "outro"),  # tipo errado
            _row("3", "ERROR"),  # falha técnica
            _row("4", "FOUND", "MATERIAL_BANCO", "x"),  # sem candidato no gabarito
            _row("5", "NOT_FOUND"),  # sem gabarito
        ]
        result = GoldenEvaluator().evaluate(rows, labels)
        verdicts = {i.item_id: i.verdict for i in result.items}

        assert verdicts == {
            "1": Verdict.PASS,
            "2": Verdict.FAIL,
            "3": Verdict.ERROR,
            "4": Verdict.PASS,
            "5": Verdict.UNLABELED,
        }
        assert (result.labeled, result.passed, result.failed, result.errors) == (4, 2, 1, 1)
        assert result.accuracy == 0.5
        assert result.candidate_accuracy == 1.0
        assert result.found_precision == 2 / 3  # 3 previstos FOUND, 2 corretos
        assert result.found_recall == 2 / 3  # 3 esperados FOUND, 2 corretos
        assert result.f1 == pytest.approx(2 / 3)  # média harmônica de 2/3 e 2/3
        assert result.specificity == 0.0  # o único "não encontrado" esperado deu erro técnico
        assert (result.mean_score_passed, result.mean_score_failed) == (0.9, 0.9)
        assert result.confusion["LPU"]["NLPU_PRICING"] == 1
        assert result.confusion["NOT_FOUND"]["ERROR"] == 1

    def test_wrong_candidate_fails(self) -> None:
        labels = {"1": _label("1", "FOUND", "LPU", "Parede drywall")}
        result = GoldenEvaluator().evaluate([_row("1", "FOUND", "LPU", "Forro")], labels)
        item = result.items[0]
        assert item.verdict is Verdict.FAIL
        assert (item.status_ok, item.type_ok, item.candidate_ok) == (True, True, False)
        # Métricas de classe ignoram o candidato; a acurácia (resultado final) não.
        assert (result.type_accuracy, result.found_precision, result.found_recall) == (1, 1, 1)
        assert (result.accuracy, result.candidate_accuracy) == (0, 0)

    def test_error_is_never_right_class(self) -> None:
        labels = {"1": _label("1", "NOT_FOUND")}
        result = GoldenEvaluator().evaluate([_row("1", "ERROR")], labels)
        assert (result.type_accuracy, result.specificity) == (0, 0)

    def test_without_labels_rates_are_none(self) -> None:
        result = GoldenEvaluator().evaluate([_row("1", "NOT_FOUND")], {})
        assert result.labeled == 0
        assert result.accuracy is None
        assert (result.f1, result.specificity) == (None, None)
        assert (result.mean_score_passed, result.mean_score_failed) == (None, None)

    def test_specificity_and_confidence_by_verdict(self) -> None:
        labels = {
            "1": _label("1", "NOT_FOUND"),
            "2": _label("2", "NOT_FOUND"),
            "3": _label("3", "FOUND", "LPU"),
            "4": _label("4", "FOUND", "LPU"),
        }
        rows = [
            _row("1", "NOT_FOUND"),  # não casou: correto
            {**_row("2", "FOUND", "LPU", "falso"), "score": 0.6},  # casou indevidamente
            {**_row("3", "FOUND", "LPU", "a"), "score": 0.9},
            {**_row("4", "FOUND", "LPU", "b"), "score": 0.7},
        ]
        result = GoldenEvaluator().evaluate(rows, labels)
        assert result.specificity == 0.5
        assert result.mean_score_passed == pytest.approx(0.8)  # itens 3 e 4
        assert result.mean_score_failed == pytest.approx(0.6)  # item 2
        assert result.f1 == pytest.approx(2 * (2 / 3) * 1 / (2 / 3 + 1))  # P=2/3, R=1
