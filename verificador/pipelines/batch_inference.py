"""Inferência em lote: executa a cascata de agentes para cada item do dataset."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

import pandas as pd
from loguru import logger

from verificador.config.settings import DatasetSettings, PathSettings
from verificador.logging_config import fmt_duration, fmt_int, fmt_score
from verificador.models.schemas import InferenceRecord, MatchStatus, OrchestrationResult
from verificador.orchestration.orchestrator import AgentOrchestrator
from verificador.pipelines.dataset import BudgetItemLoader

Clock = Callable[[], datetime]


class BatchProgress(Protocol):
    """Acompanha o lote item a item (fila do painel, por exemplo)."""

    def item_started(self, position: int, item_id: str) -> None:
        """O item na posição `position` (1 = primeiro) começou a ser analisado."""

    def item_finished(self, position: int, record: InferenceRecord) -> None:
        """O item terminou, com o registro de saída."""

    def should_stop(self) -> bool:
        """True interrompe o lote antes do próximo item (ex.: cancelado no painel)."""
        return False


def utc_now() -> datetime:
    """Relógio padrão do pipeline (UTC, com fuso).

    Returns:
        Data e hora atuais em UTC.
    """
    return datetime.now(UTC)


class BatchInferencePipeline:
    """Percorre o dataset, chama o orquestrador e monta o DataFrame de saída.

    Um erro isolado em um item vira uma linha ERROR e o lote continua.
    """

    def __init__(
        self,
        orchestrator: AgentOrchestrator,
        pipeline_version: str,
        dataset_settings: DatasetSettings | None = None,
        executed_agents_separator: str = " > ",
        clock: Clock = utc_now,
    ) -> None:
        """Guarda as dependências do lote.

        Args:
            orchestrator: Orquestrador que executa a cascata para cada item.
            pipeline_version: Versão gravada em cada linha de saída.
            dataset_settings: Nomes das colunas do dataset. Se None, usa os padrões.
            executed_agents_separator: Separador da coluna AGENTES_EXECUTADOS.
            clock: Função que devolve o horário de execução (injetável em testes).
        """
        self._orchestrator = orchestrator
        self._pipeline_version = pipeline_version
        self._loader = BudgetItemLoader(dataset_settings or DatasetSettings())
        self._separator = executed_agents_separator
        self._clock = clock

    def run(
        self,
        df_items: pd.DataFrame,
        run_id: str | None = None,
        progress: BatchProgress | None = None,
    ) -> pd.DataFrame:
        """Executa a inferência para todos os registros e devolve os resultados.

        Registra no log, passo a passo: o início do lote, cada item (posição, agentes
        consultados e desfecho, com estimativa do tempo restante) e o resumo final.

        Args:
            df_items: Dataset de itens de orçamento.
            run_id: Identificador da execução. Se None, gera um UUID.
            progress: Acompanhamento item a item; `should_stop()` interrompe o lote
                (o resultado traz só os itens já processados).

        Returns:
            DataFrame com uma linha por item processado, nas colunas de `InferenceRecord`.

        Raises:
            DatasetValidationError: Se o dataset não atender ao contrato mínimo.
        """
        self._loader.validate(df_items)
        run_id = run_id or uuid.uuid4().hex
        total = len(df_items)
        started = time.perf_counter()
        self._log_start(run_id, total)
        records: list[InferenceRecord] = []
        for position, (_, row) in enumerate(df_items.iterrows(), start=1):
            if progress is not None and progress.should_stop():
                logger.warning(
                    "Lote {run} interrompido a pedido após {done} de {total} itens",
                    run=run_id[:8],
                    done=len(records),
                    total=total,
                    run_id=run_id,
                    event="batch_stopped",
                )
                break
            item_id = self._log_item_header(row, position, total)
            if progress is not None:
                progress.item_started(position, item_id)
            record = self._process_row(row, run_id)
            records.append(record)
            self._log_item_done(record, position, total, started)
            if progress is not None:
                progress.item_finished(position, record)
        result = self._to_dataframe(records)
        self._log_finish(run_id, result, started)
        return result

    # -- Logs passo a passo ------------------------------------------------------------

    def _catalog_names(self) -> dict[str, str]:
        """Tipo de candidato -> nome de exibição do agente que o devolve."""
        names = {}
        for agent in self._orchestrator.agents:
            candidate_type = getattr(agent, "candidate_type", None)
            if candidate_type is not None:
                names[str(getattr(candidate_type, "value", candidate_type))] = str(
                    getattr(agent, "display_name", agent.name)
                )
        return names

    def _log_start(self, run_id: str, total: int) -> None:
        """Início do lote: quantidade de itens, cascata e modelos.

        Args:
            run_id: Identificador da execução.
            total: Quantidade de itens.
        """
        agents = self._orchestrator.agents
        chain = " › ".join(str(getattr(a, "display_name", a.name)) for a in agents)
        models = sorted(
            {m for a in agents if (m := getattr(getattr(a, "decider", None), "model", None))}
        )
        logger.info(
            "Lote {run} iniciado: {total} itens · cascata {chain} · modelo {models}",
            run=run_id[:8],
            total=total,
            chain=chain,
            models=", ".join(models) or "—",
            run_id=run_id,
            pipeline_version=self._pipeline_version,
            event="batch_started",
        )

    def _log_item_header(self, row: pd.Series, position: int, total: int) -> str:
        """Linha de abertura do item: posição na fila, ID, descrição e unidade.

        Args:
            row: Linha do dataset.
            position: Posição do item (1 = primeiro).
            total: Quantidade de itens do lote.

        Returns:
            ID do item (texto vazio se a coluna faltar).
        """
        id_column, name_column = self._loader.required_columns
        item_id = str(row.get(id_column, ""))
        unit_column = self._loader.unit_column
        unit = str(row.get(unit_column, "") or "") if unit_column else ""
        logger.info(
            "[{position}/{total}] {item_id} · {item_name}{unit}",
            position=position,
            total=total,
            item_id=item_id,
            item_name=str(row.get(name_column, "")),
            unit=f" ({unit})" if unit else "",
            event="item_started",
        )
        return item_id

    def _log_item_done(
        self, record: InferenceRecord, position: int, total: int, started: float
    ) -> None:
        """Desfecho do item, com o tempo gasto e a estimativa do que falta.

        Args:
            record: Registro de saída do item.
            position: Posição do item (1 = primeiro).
            total: Quantidade de itens do lote.
            started: `time.perf_counter()` do início do lote.
        """
        remaining = total - position
        elapsed_ms = (time.perf_counter() - started) * 1000
        eta = (
            f"faltam {remaining} · ~{fmt_duration(elapsed_ms / position * remaining)}"
            if remaining
            else "último item"
        )
        fields = {
            "item_id": record.item_id,
            "status": record.status.value,
            "latency": fmt_duration(record.latency_ms),
            "eta": eta,
            "event": "item_finished",
        }
        if record.status is MatchStatus.FOUND:
            catalog_type = record.candidate_type.value if record.candidate_type else ""
            logger.success(
                "  ✓ {item_id} → {catalog}: {candidate} (score {score}) · {latency} · {eta}",
                catalog=self._catalog_names().get(catalog_type, catalog_type),
                candidate=record.candidate,
                score=fmt_score(record.score),
                **fields,
            )
        elif record.status is MatchStatus.NOT_FOUND:
            logger.info(
                "  – {item_id} → não encontrado em nenhum catálogo · {latency} · {eta}", **fields
            )
        else:
            logger.warning(
                "  ! {item_id} → erro técnico: {error} · {latency} · {eta}",
                error=record.error_message,
                **fields,
            )

    @staticmethod
    def _log_finish(run_id: str, result: pd.DataFrame, started: float) -> None:
        """Resumo do lote: desfechos, tokens e duração.

        Args:
            run_id: Identificador da execução.
            result: DataFrame de saída.
            started: `time.perf_counter()` do início do lote.
        """
        counts = result["status"].value_counts() if not result.empty else {}
        logger.success(
            "Lote {run} concluído em {duration}: {found} encontrados · {not_found} não "
            "encontrados · {errors} com erro · {tokens_in}→{tokens_out} tokens",
            run=run_id[:8],
            duration=fmt_duration((time.perf_counter() - started) * 1000),
            found=int(counts.get("FOUND", 0)),
            not_found=int(counts.get("NOT_FOUND", 0)),
            errors=int(counts.get("ERROR", 0)),
            tokens_in=fmt_int(result["input_tokens"].sum() if not result.empty else 0),
            tokens_out=fmt_int(result["output_tokens"].sum() if not result.empty else 0),
            items=len(result),
            run_id=run_id,
            event="batch_finished",
        )

    def _process_row(self, row: pd.Series, run_id: str) -> InferenceRecord:
        """Processa uma linha; qualquer falha inesperada vira registro ERROR.

        Args:
            row: Linha do dataset de entrada.
            run_id: Identificador da execução.

        Returns:
            Registro de saída do item.
        """
        executed_at = self._clock()
        try:
            item = self._loader.to_item(row)
            result = self._orchestrator.run_item(item)
            return self._record_from_result(
                item.item_id, item.item_name, item.unit, result, run_id, executed_at
            )
        # Captura ampla de propósito: um item com problema não pode parar o lote.
        except Exception as exc:
            message = f"Falha ao processar o item: {type(exc).__name__}: {exc}"
            logger.opt(exception=True).error(
                "Falha inesperada no item do lote {run}", run=run_id[:8], event="item_error"
            )
            return self._error_record(row, message, run_id, executed_at)

    def _record_from_result(
        self,
        item_id: str,
        item_name: str,
        unit: str | None,
        result: OrchestrationResult,
        run_id: str,
        executed_at: datetime,
    ) -> InferenceRecord:
        """Converte o resultado do orquestrador na linha de saída.

        Args:
            item_id: Identificador do item.
            item_name: Descrição do item.
            unit: Unidade do item, se houver.
            result: Resultado da cascata para o item.
            run_id: Identificador da execução.
            executed_at: Momento em que o item começou a ser processado.

        Returns:
            Registro de saída do item.
        """
        response = result.response
        input_tokens, output_tokens = result.tokens
        return InferenceRecord(
            item_id=item_id,
            item_name=item_name,
            unit=unit,
            candidate=response.candidate,
            candidate_code=response.candidate_code,
            score=response.score,
            justification=response.justification,
            candidate_type=response.candidate_type,
            status=response.status,
            executed_agents=self._separator.join(result.executed_agents),
            latency_ms=round(result.total_latency_ms, 4),
            latency_by_agent_ms=json.dumps(result.latency_by_agent, ensure_ascii=False),
            trace_by_agent=json.dumps(result.trace_by_agent, ensure_ascii=False),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            pipeline_version=self._pipeline_version,
            run_id=run_id,
            executed_at=executed_at,
            error_message=result.error_message,
        )

    def _error_record(
        self, row: pd.Series, message: str, run_id: str, executed_at: datetime
    ) -> InferenceRecord:
        """Registro ERROR que preserva o ID e o nome originais do item.

        Args:
            row: Linha do dataset de entrada que falhou.
            message: Descrição da falha.
            run_id: Identificador da execução.
            executed_at: Momento em que o item começou a ser processado.

        Returns:
            Registro de saída com status ERROR.
        """
        id_column, name_column = self._loader.required_columns
        return InferenceRecord(
            item_id=str(row.get(id_column, "")),
            item_name=str(row.get(name_column, "")),
            justification=message,
            status=MatchStatus.ERROR,
            executed_agents="",
            latency_ms=0.0,
            latency_by_agent_ms="{}",
            pipeline_version=self._pipeline_version,
            run_id=run_id,
            executed_at=executed_at,
            error_message=message,
        )

    @staticmethod
    def _to_dataframe(records: list[InferenceRecord]) -> pd.DataFrame:
        """Converte os registros em DataFrame com tipos estáveis para CSV e Parquet.

        Args:
            records: Registros de saída, um por item.

        Returns:
            DataFrame com score como `Float64`, latency_ms como `float64`, tokens como
            `int64`, executed_at como datetime UTC e as demais colunas como `string`.
        """
        df = pd.DataFrame([r.to_row() for r in records], columns=InferenceRecord.column_names())
        df["score"] = pd.to_numeric(df["score"], errors="coerce").astype("Float64")
        df["latency_ms"] = df["latency_ms"].astype("float64")
        df[["input_tokens", "output_tokens"]] = df[["input_tokens", "output_tokens"]].astype(
            "int64"
        )
        df["executed_at"] = pd.to_datetime(df["executed_at"], utc=True)
        typed = {"score", "latency_ms", "input_tokens", "output_tokens", "executed_at"}
        text_columns = [c for c in df.columns if c not in typed]
        df[text_columns] = df[text_columns].astype("string")
        return df


class InferenceResultWriter:
    """Grava o resultado em CSV e Parquet nos caminhos configurados."""

    def __init__(self, paths: PathSettings) -> None:
        """Guarda os caminhos de saída.

        Args:
            paths: Diretório e nomes dos arquivos de saída.
        """
        self._paths = paths

    def write(self, df_results: pd.DataFrame) -> tuple[Path, Path]:
        """Salva os dois formatos e devolve os caminhos gerados.

        Cria o diretório de saída se ele não existir.

        Args:
            df_results: DataFrame de resultados do pipeline.

        Returns:
            Caminhos `(csv, parquet)` dos arquivos gravados.
        """
        self._paths.output_dir.mkdir(parents=True, exist_ok=True)
        csv_path, parquet_path = self._paths.output_csv, self._paths.output_parquet
        df_results.to_csv(csv_path, index=False, encoding="utf-8")
        df_results.to_parquet(parquet_path, index=False, engine="pyarrow")
        logger.info(
            "Resultado gravado em {csv} e {parquet}",
            csv=str(csv_path),
            parquet=str(parquet_path),
            event="results_written",
        )
        return csv_path, parquet_path


def run_batch_inference(
    df_items: pd.DataFrame,
    orchestrator: AgentOrchestrator,
    *,
    pipeline_version: str | None = None,
    dataset_settings: DatasetSettings | None = None,
    run_id: str | None = None,
) -> pd.DataFrame:
    """Função de conveniência com a assinatura pedida para o pipeline batch.

    Sem `pipeline_version`, usa a versão do `settings.toml`.

    Args:
        df_items: Dataset de itens de orçamento.
        orchestrator: Orquestrador que executa a cascata para cada item.
        pipeline_version: Versão gravada em cada linha. Se None, lê do TOML.
        dataset_settings: Nomes das colunas do dataset. Se None, usa os padrões.
        run_id: Identificador da execução. Se None, gera um UUID.

    Returns:
        DataFrame com uma linha por item, nas colunas de `InferenceRecord`.

    Raises:
        DatasetValidationError: Se o dataset não atender ao contrato mínimo.
    """
    if pipeline_version is None:
        from verificador.config import load_settings

        pipeline_version = load_settings().pipeline.version
    pipeline = BatchInferencePipeline(orchestrator, pipeline_version, dataset_settings)
    return pipeline.run(df_items, run_id=run_id)
