"""Gabarito do Golden Dataset e avaliação dos resultados contra ele."""

from verificador.golden.evaluation import (
    GoldenEvaluation,
    GoldenEvaluator,
    ItemEvaluation,
    Verdict,
    outcome_of,
)
from verificador.golden.labels import GoldenDatasetStore, GoldenLabel

__all__ = [
    "GoldenDatasetStore",
    "GoldenEvaluation",
    "GoldenEvaluator",
    "GoldenLabel",
    "ItemEvaluation",
    "Verdict",
    "outcome_of",
]
