"""Testes do pipeline em lote, da gravação e das métricas operacionais."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from tests.conftest import StubAgent
from verificador.config import AppSettings
from verificador.models.schemas import AgentResponse, BudgetItem, CandidateType, InferenceRecord
from verificador.orchestration import AgentOrchestrator
from verificador.pipelines import (
    BatchInferencePipeline,
    BudgetItemLoader,
    DatasetValidationError,
    InferenceResultWriter,
    OperationalMetricsCalculator,
    run_batch_inference,
)

VOLATILE_COLUMNS = ["latency_ms", "latency_by_agent_ms", "run_id", "executed_at"]


@pytest.fixture
def pipeline(orchestrator: AgentOrchestrator, settings: AppSettings) -> BatchInferencePipeline:
    return BatchInferencePipeline(orchestrator, settings.pipeline.version, settings.dataset)


class TestBatchInference:
    def test_preserves_all_input_ids(
        self, pipeline: BatchInferencePipeline, sample_items: pd.DataFrame
    ) -> None:
        """(7) Todos os IDs de entrada estão na saída, na mesma ordem."""
        result = pipeline.run(sample_items)
        assert result["item_id"].tolist() == sample_items["item_id"].tolist()
        assert result["item_name"].tolist() == sample_items["item_name"].tolist()

    def test_output_has_expected_columns(
        self, pipeline: BatchInferencePipeline, sample_items: pd.DataFrame
    ) -> None:
        """(8) As colunas exigidas estão presentes."""
        result = pipeline.run(sample_items)
        assert set(InferenceRecord.REQUIRED_COLUMNS) <= set(result.columns)
        assert list(result.columns) == InferenceRecord.column_names()

    def test_covers_all_outcomes(
        self, pipeline: BatchInferencePipeline, sample_items: pd.DataFrame
    ) -> None:
        result = pipeline.run(sample_items)
        assert result["candidate_type"].fillna("NOT_FOUND").tolist() == [
            "MATERIAL_BANCO",
            "NLPU_PRICING",
            "LPU",
            "NOT_FOUND",
        ]
        assert result["pipeline_version"].nunique() == 1
        assert result["run_id"].nunique() == 1

    def test_batch_is_deterministic(
        self, pipeline: BatchInferencePipeline, sample_items: pd.DataFrame
    ) -> None:
        """(9) Fora latência, timestamp e run_id, duas execuções são idênticas."""
        first = pipeline.run(sample_items).drop(columns=VOLATILE_COLUMNS)
        second = pipeline.run(sample_items).drop(columns=VOLATILE_COLUMNS)
        pd.testing.assert_frame_equal(first, second)

    def test_isolated_error_does_not_stop_batch(
        self, settings: AppSettings, sample_items: pd.DataFrame
    ) -> None:
        """Um item com falha vira ERROR e os demais seguem."""

        def flaky(item: BudgetItem) -> AgentResponse:
            if item.item_id == "T-2":
                raise ConnectionError("falha de rede simulada")
            return AgentResponse.found("c", 0.9, "stub", CandidateType.LPU)

        orchestrator = AgentOrchestrator([StubAgent("flaky", flaky)])
        result = BatchInferencePipeline(orchestrator, "test").run(sample_items)

        assert result["status"].tolist() == ["FOUND", "ERROR", "FOUND", "FOUND"]
        error_row = result[result["item_id"] == "T-2"].iloc[0]
        assert "ConnectionError" in error_row["error_message"]
        assert pd.isna(error_row["candidate"])

    def test_run_batch_inference_function(
        self, orchestrator: AgentOrchestrator, sample_items: pd.DataFrame, settings: AppSettings
    ) -> None:
        result = run_batch_inference(sample_items, orchestrator)
        assert len(result) == len(sample_items)
        assert result["pipeline_version"].iloc[0] == settings.pipeline.version


class TestWriterAndLoader:
    def test_writes_csv_and_parquet(
        self,
        pipeline: BatchInferencePipeline,
        sample_items: pd.DataFrame,
        settings: AppSettings,
        tmp_path: Path,
    ) -> None:
        """(10) CSV e Parquet são gerados e relidos com o mesmo conteúdo."""
        paths = settings.paths.model_copy(update={"output_dir": tmp_path / "out"})
        result = pipeline.run(sample_items)
        csv_path, parquet_path = InferenceResultWriter(paths).write(result)

        assert csv_path.exists() and parquet_path.exists()
        from_csv = pd.read_csv(csv_path, dtype={"item_id": str})
        from_parquet = pd.read_parquet(parquet_path)
        assert from_csv["item_id"].tolist() == from_parquet["item_id"].tolist()
        assert list(from_csv.columns) == list(from_parquet.columns)
        pd.testing.assert_frame_equal(from_parquet, result)

    def test_loader_reads_example_dataset(self, settings: AppSettings) -> None:
        df = BudgetItemLoader(settings.dataset).load(settings.paths.input_csv)
        assert len(df) >= 10
        assert df["item_id"].is_unique

    @pytest.mark.parametrize(
        ("frame", "message"),
        [
            (pd.DataFrame({"item_id": ["1"]}), "ausentes"),
            (pd.DataFrame({"item_id": ["1", "1"], "item_name": ["a", "b"]}), "duplicado"),
            (pd.DataFrame({"item_id": ["1"], "item_name": ["  "]}), "vazia"),
        ],
    )
    def test_loader_rejects_invalid_dataset(
        self, settings: AppSettings, frame: pd.DataFrame, message: str
    ) -> None:
        with pytest.raises(DatasetValidationError, match=message):
            BudgetItemLoader(settings.dataset).validate(frame)


class TestOperationalMetrics:
    def test_metrics_from_results(
        self, pipeline: BatchInferencePipeline, sample_items: pd.DataFrame
    ) -> None:
        metrics = OperationalMetricsCalculator().calculate(pipeline.run(sample_items))
        assert metrics.total_items == 4
        assert (metrics.found, metrics.not_found, metrics.error) == (3, 1, 0)
        assert metrics.candidates_by_type == {"MATERIAL_BANCO": 1, "NLPU_PRICING": 1, "LPU": 1}
        assert metrics.candidate_found_rate == pytest.approx(0.75)
        assert metrics.mean_latency_ms > 0
        assert metrics.p95_latency_ms > 0
        assert "Itens com equivalente: 75.0%" in metrics.to_report()
