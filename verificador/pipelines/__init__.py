"""Pipelines de dados: leitura, inferência em lote, gravação e métricas."""

from verificador.pipelines.batch_inference import (
    BatchInferencePipeline,
    InferenceResultWriter,
    run_batch_inference,
)
from verificador.pipelines.dataset import BudgetItemLoader, DatasetValidationError
from verificador.pipelines.history import (
    ResultsFileError,
    RunHistory,
    RunManifest,
    parse_results_file,
    parse_results_text,
    read_results_csv,
    results_template_xlsx,
)
from verificador.pipelines.metrics import OperationalMetrics, OperationalMetricsCalculator

__all__ = [
    "BatchInferencePipeline",
    "BudgetItemLoader",
    "DatasetValidationError",
    "InferenceResultWriter",
    "OperationalMetrics",
    "OperationalMetricsCalculator",
    "ResultsFileError",
    "RunHistory",
    "RunManifest",
    "parse_results_file",
    "parse_results_text",
    "read_results_csv",
    "results_template_xlsx",
    "run_batch_inference",
]
