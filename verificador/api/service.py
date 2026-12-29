"""Serviço do painel web: reúne pipeline, agentes, KBs e gabarito atrás de uma API simples.

Toda a lógica que o painel usa fica aqui, sem depender do FastAPI, para poder ser
testada diretamente. As rotas HTTP (`verificador/api/app.py`) só validam a entrada e
chamam este serviço.
"""

from __future__ import annotations

import io
import math
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pandas as pd
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field

from verificador.agents import AgentFactory, CandidateEvaluation, CatalogMatchAgent
from verificador.api.jobs import CANCELLED, DONE, BatchJob, JobRegistry
from verificador.config import PROJECT_ROOT, AppSettings
from verificador.golden import GoldenDatasetStore, GoldenEvaluator, GoldenLabel
from verificador.knowledge import KnowledgeBaseRepository
from verificador.models.schemas import BudgetItem
from verificador.orchestration import AgentOrchestrator
from verificador.pipelines import (
    BatchInferencePipeline,
    BudgetItemLoader,
    OperationalMetricsCalculator,
    RunHistory,
    RunManifest,
    parse_results_file,
)
from verificador.pricing import CostEstimator

# Colunas comparadas entre a execução do painel e o resultado gravado.
DIFF_COLUMNS: tuple[str, ...] = ("status", "candidate_type", "candidate", "score")


class RunParameters(BaseModel):
    """Sobrescritas que o painel aplica sobre o TOML numa execução de teste."""

    model_config = ConfigDict(frozen=True)

    agent_order: tuple[str, ...] | None = Field(default=None, min_length=1)
    thresholds: dict[str, float] = Field(default_factory=dict)
    model: str | None = Field(
        default=None, description='"provedor:modelo" para todos os agentes; None mantém o TOML'
    )
    top_k: int | None = Field(default=None, ge=1, le=100)


def _relative(path: Path) -> str:
    """Caminho relativo à raiz do projeto, quando possível (para exibição).

    Args:
        path: Caminho absoluto.

    Returns:
        Caminho relativo com barras normais, ou o absoluto se estiver fora do projeto.
    """
    try:
        return path.relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return str(path)


def _clean(value: Any) -> Any:
    """Converte valores do pandas em tipos serializáveis em JSON.

    Args:
        value: Valor de uma célula do DataFrame.

    Returns:
        None para nulos/NaN, texto ISO para datas, `float`/`int` nativos e o próprio
        valor nos demais casos.
    """
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if hasattr(value, "item"):  # escalares numpy
        return value.item()
    return value


def dataframe_to_rows(df: pd.DataFrame) -> list[dict[str, Any]]:
    """DataFrame de resultados -> lista de dicionários prontos para JSON.

    Args:
        df: DataFrame no formato de `InferenceRecord`.

    Returns:
        Uma linha por item, com nulos como None e datas em ISO 8601.
    """
    return [
        {column: _clean(value) for column, value in row.items()}
        for row in df.astype(object).to_dict(orient="records")
    ]


def _same(a: Any, b: Any) -> bool:
    """Igualdade tolerante a None/NaN e a ruído de ponto flutuante.

    Args:
        a: Valor anterior.
        b: Valor atual.

    Returns:
        True se os valores forem equivalentes.
    """
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, int | float) and isinstance(b, int | float):
        return math.isclose(float(a), float(b), abs_tol=1e-9)
    return str(a) == str(b)


@dataclass(frozen=True)
class BatchRun:
    """Lote preparado: configuração, itens, pipeline montado e linha de base."""

    settings: AppSettings
    df_items: pd.DataFrame
    source: str
    pipeline: BatchInferencePipeline
    save: bool
    run_id: str
    baseline: pd.DataFrame | None
    # Referência da conferência; None usa o gabarito do painel.
    labels: Mapping[str, GoldenLabel] | None = None


class PanelService:
    """Operações do painel: configuração, KBs, busca, testes, lotes e gabarito."""

    def __init__(self, settings: AppSettings) -> None:
        """Guarda a configuração base e prepara gabarito, KBs e métricas.

        Args:
            settings: Configuração validada (normalmente, a do TOML).
        """
        self._settings = settings
        self._golden = GoldenDatasetStore(settings.paths.golden_csv)
        self._evaluator = GoldenEvaluator()
        self._metrics = OperationalMetricsCalculator()
        self._repository = KnowledgeBaseRepository(settings)
        self._history = RunHistory(settings.paths)
        self._costs = CostEstimator(settings.llm)
        self._jobs = JobRegistry()
        # Resultado gravado antes de o histórico existir vira a primeira execução dele.
        self._history.import_legacy()

    @property
    def settings(self) -> AppSettings:
        """Configuração base do painel."""
        return self._settings

    @property
    def golden(self) -> GoldenDatasetStore:
        """Armazenamento do gabarito."""
        return self._golden

    # -- Configuração ------------------------------------------------------------------

    def effective_settings(self, params: RunParameters | None = None) -> AppSettings:
        """Configuração com a ordem, os limiares e o modelo pedidos pelo painel.

        Args:
            params: Sobrescritas da execução. None mantém o TOML.

        Returns:
            Configuração validada.

        Raises:
            pydantic.ValidationError: Se a ordem ou os limiares forem inválidos.
            ValueError: Se um limiar citar agente sem bloco de configuração.
        """
        if params is None:
            return self._settings
        overrides: dict[str, dict[str, Any]] = {}
        if params.agent_order:
            overrides["orchestrator"] = {"agent_order": params.agent_order}
        agents: dict[str, dict[str, Any]] = {}
        if params.thresholds:
            unknown = sorted(set(params.thresholds) - set(self._settings.agents))
            if unknown:
                raise ValueError(f"limiar para agente desconhecido: {unknown}")
            for name, value in params.thresholds.items():
                agents[name] = {"threshold": value}
        if params.model:
            # Um modelo escolhido no painel vale para todos os agentes da execução.
            for name in self._settings.agents:
                agents.setdefault(name, {})["model"] = None
        if agents:
            overrides["agents"] = {
                name: {**self._settings.agents[name].model_dump(), **values}
                for name, values in agents.items()
            }
        if params.model:
            overrides["llm"] = {"model": params.model}
        if params.top_k:
            overrides["retrieval"] = {"top_k": params.top_k}
        return self._settings.with_overrides(**overrides) if overrides else self._settings

    def describe(self) -> dict[str, Any]:
        """Configuração exibida no painel.

        Returns:
            Pipeline, modelo do LLM e provedores do seletor, ordem padrão, agentes (limiar,
            tipo, modelo e KB), retrieval e caminhos.
        """
        factory = AgentFactory(self._settings)
        agents = []
        for name, agent_settings in self._settings.agents.items():
            kb = self._repository.describe(name)
            agents.append(
                {
                    "name": name,
                    "display_name": agent_settings.label,
                    "threshold": agent_settings.threshold,
                    "candidate_type": factory.candidate_type(name),
                    "model": self._settings.model_for(name),
                    "catalog_version": kb["version"],
                    "catalog_items": kb["items"],
                }
            )
        paths = self._settings.paths
        llm = self._settings.llm
        return {
            "pipeline": self._settings.pipeline.model_dump(),
            "llm": {
                "model": llm.model,
                "default_provider": llm.default_provider,
                "providers": self._settings.provider_choices(),
                "effort": llm.effort,
                "use_disk_cache": llm.use_disk_cache,
                "missing_credentials": self._settings.missing_credentials(),
            },
            "retrieval": {"top_k": self._settings.retrieval.top_k},
            "agent_order": list(self._settings.orchestrator.agent_order),
            "agents": agents,
            "paths": {
                "input_csv": _relative(paths.input_csv),
                "output_csv": _relative(paths.output_csv),
                "golden_csv": _relative(paths.golden_csv),
                "sources_dir": _relative(paths.sources_dir),
                "knowledge_base_dir": _relative(paths.knowledge_base_dir),
            },
        }

    def catalog_names(self) -> dict[str, str]:
        """Nome de cada catálogo no painel, por código (`candidate_type`)."""
        factory = AgentFactory(self._settings)
        return {
            factory.candidate_type(name): agent.label
            for name, agent in self._settings.agents.items()
        }

    # -- Bases de conhecimento ---------------------------------------------------------

    def knowledge_bases(self) -> list[dict[str, Any]]:
        """KBs publicadas de todos os agentes, com proveniência e itens enriquecidos.

        Returns:
            Um registro por agente, com o resumo da KB e os itens.
        """
        result = []
        for name, agent_settings in self._settings.agents.items():
            kb = self._repository.get(name)
            result.append(
                {
                    **self._repository.describe(name),
                    "display_name": agent_settings.label,
                    "items": [item.model_dump(mode="json") for item in kb.items],
                }
            )
        return result

    def rebuild_knowledge_bases(self) -> list[dict[str, Any]]:
        """Roda o Knowledge Builder de novo para todas as bases de origem.

        Returns:
            Resumo de cada KB publicada.
        """
        self._repository.build_all()
        return [self._repository.describe(name) for name in self._settings.agents]

    def search(self, query: str, unit: str | None = None, top_k: int = 5) -> list[dict[str, Any]]:
        """Busca o texto em todas as KBs (só retrieval + regras, sem LLM).

        Args:
            query: Descrição do item.
            unit: Unidade do item, para as regras de unidade compatível.
            top_k: Candidatos por KB.

        Returns:
            Um registro por agente da ordem configurada, com os candidatos avaliados.
        """
        settings = self.effective_settings(RunParameters(top_k=top_k))
        factory = AgentFactory(settings)
        item = BudgetItem(item_id="BUSCA", item_name=query, unit=unit)
        result = []
        for name in settings.orchestrator.agent_order:
            agent = factory.create(name)
            result.append(
                {
                    "agent": name,
                    "display_name": settings.agents[name].label,
                    "candidate_type": agent.candidate_type.value,
                    "threshold": agent.threshold,
                    "candidates": [
                        self._evaluation_dict(agent, e) for e in agent.evaluate_candidates(item)
                    ],
                }
            )
        return result

    # -- Dataset de entrada e resultado gravado ----------------------------------------

    def input_items(self) -> dict[str, Any]:
        """Itens do CSV de entrada configurado.

        Returns:
            Caminho do CSV e os itens (ID, nome e unidade).

        Raises:
            FileNotFoundError: Se o CSV não existir.
            DatasetValidationError: Se o CSV não atender ao contrato mínimo.
        """
        loader = BudgetItemLoader(self._settings.dataset)
        df = loader.load(self._settings.paths.input_csv)
        items = [loader.to_item(row).model_dump() for _, row in df.iterrows()]
        return {"path": _relative(self._settings.paths.input_csv), "items": items}

    def _read_saved_results(self) -> pd.DataFrame | None:
        """Linhas da execução mais recente do histórico, ou None com o histórico vazio.

        Returns:
            DataFrame com as colunas numéricas convertidas e vazios como None.
        """
        latest = self._history.latest()
        return self._history.load(latest) if latest else None

    def _manifest_dict(self, manifest: RunManifest) -> dict[str, Any]:
        """Metadados de uma execução para o painel.

        Args:
            manifest: Execução do histórico.

        Returns:
            Metadados serializáveis em JSON.
        """
        return manifest.model_dump(mode="json")

    def saved_results(self, run_id: str | None = None) -> dict[str, Any]:
        """Resultado de uma execução do histórico, com métricas e avaliação contra o gabarito.

        Só lê o que foi gravado: não chama o modelo.

        Args:
            run_id: Execução desejada; None usa a mais recente.

        Returns:
            `available=False` se não houver a execução; senão, linhas, métricas,
            avaliação (contra o gabarito atual) e os metadados da execução.

        Raises:
            KeyError: Se `run_id` foi informado e não existe no histórico.
        """
        manifest = self._history.get(run_id) if run_id else self._history.latest()
        path = _relative(self._history.runs_dir)
        if manifest is None:
            if run_id:
                raise KeyError(f"execução {run_id} não está no histórico")
            return {"available": False, "path": path}
        df = self._history.load(manifest)
        if df.empty or "item_id" not in df.columns:
            return {"available": False, "path": path, "outdated_format": True}
        rows = dataframe_to_rows(df)
        return {
            "available": True,
            "path": f"{path}/{manifest.folder}",
            "run": self._manifest_dict(manifest),
            "run_id": manifest.run_id,
            "pipeline_version": manifest.pipeline_version,
            "executed_at": manifest.executed_at.isoformat(),
            "rows": rows,
            "metrics": self._metrics.calculate(df).model_dump(),
            "evaluation": self._evaluator.evaluate(rows, self._golden.by_id()).model_dump(),
            "cost": self._costs.of_rows(rows).model_dump(),
        }

    def history(self) -> dict[str, Any]:
        """Histórico de execuções com as métricas de cada uma e a predição por item.

        A avaliação de todas as execuções usa o gabarito atual, para que a comparação
        entre elas seja justa.

        Returns:
            `runs` (mais recente primeiro, com métricas operacionais e de qualidade) e
            `items` (para cada item, a predição, o candidato e a conferência em cada
            execução).
        """
        labels = self._golden.by_id()
        runs: list[dict[str, Any]] = []
        items: dict[str, dict[str, Any]] = {}
        for manifest in self._history.list():
            df = self._history.load(manifest)
            if df.empty or "item_id" not in df.columns:
                continue
            rows = dataframe_to_rows(df)
            metrics = self._metrics.calculate(df)
            evaluation = self._evaluator.evaluate(rows, labels)
            runs.append(
                {
                    **self._manifest_dict(manifest),
                    "metrics": metrics.model_dump(),
                    "evaluation": evaluation.model_dump(exclude={"items"}),
                    "cost": self._costs.of_rows(rows).model_dump(),
                }
            )
            verdicts = {e.item_id: e.verdict.value for e in evaluation.items}
            for row in rows:
                entry = items.setdefault(
                    str(row["item_id"]),
                    {"item_id": row["item_id"], "item_name": row.get("item_name"), "runs": {}},
                )
                entry["runs"][manifest.run_id] = {
                    "status": row.get("status"),
                    "candidate_type": row.get("candidate_type"),
                    "candidate": row.get("candidate"),
                    "score": row.get("score"),
                    "verdict": verdicts.get(str(row["item_id"]), "UNLABELED"),
                }
        return {
            "path": _relative(self._history.runs_dir),
            "runs": runs,
            "items": sorted(items.values(), key=lambda i: str(i["item_id"])),
        }

    def import_run(self, data: bytes, filename: str) -> dict[str, Any]:
        """Grava no histórico uma execução feita fora do painel (planilha, CSV ou JSON).

        Args:
            data: Conteúdo do arquivo.
            filename: Nome do arquivo enviado (a extensão define o formato).

        Returns:
            Metadados da execução gravada.

        Raises:
            ResultsFileError: Se o arquivo não tiver o formato esperado.
        """
        manifest = self._history.import_results(
            parse_results_file(data, filename),
            filename=Path(filename).name,
            catalog_names=self.catalog_names(),
        )
        return self._manifest_dict(manifest)

    def compare(self, run_id: str, baseline_id: str) -> dict[str, Any]:
        """Diferenças por item entre duas execuções do histórico.

        Args:
            run_id: Execução analisada.
            baseline_id: Execução de referência.

        Returns:
            Itens alterados (antes = referência, depois = analisada) e itens novos.

        Raises:
            KeyError: Se alguma das execuções não existir.
        """
        current = self._history.get(run_id)
        baseline = self._history.get(baseline_id)
        if current is None or baseline is None:
            missing = run_id if current is None else baseline_id
            raise KeyError(f"execução {missing} não está no histórico")
        rows = dataframe_to_rows(self._history.load(current))
        return self._diff(rows, self._history.load(baseline))

    # -- Teste de um item --------------------------------------------------------------

    def test_item(
        self,
        item_name: str,
        unit: str | None = None,
        item_id: str | None = None,
        params: RunParameters | None = None,
        top_k: int = 5,
        isolated: bool = True,
    ) -> dict[str, Any]:
        """Roda a cascata para um item e analisa cada agente.

        A cascata mostra o que o pipeline devolveria. A análise por agente mostra os
        candidatos recuperados da KB (com as regras do catálogo), o prompt e, com
        `isolated`, a resposta isolada também dos agentes que a cascata não chamou (uma
        chamada a mais ao LLM por agente não chamado).

        Args:
            item_name: Descrição do item.
            unit: Unidade do item, se houver.
            item_id: ID do item; quando está no gabarito, o resultado é conferido.
            params: Ordem, limiares e modelo da execução. None mantém o TOML.
            top_k: Quantidade de candidatos exibidos por agente.
            isolated: Se True, consulta também os agentes que a cascata não chamou.

        Returns:
            Resultado final, trilha da cascata, análise por agente e conferência.
        """
        settings = self.effective_settings(params)
        factory = AgentFactory(settings)
        agents = factory.create_chain()
        item = BudgetItem(item_id=item_id or "TESTE", item_name=item_name, unit=unit)
        result = AgentOrchestrator(agents).run_item(item)
        executed = {e.agent_name: e for e in result.executions}

        analysis = []
        for agent in agents:
            if not isinstance(agent, CatalogMatchAgent):
                continue
            evaluations = agent.evaluate_candidates(item)
            execution = executed.get(agent.name)
            if execution is not None:
                response = {
                    "status": execution.status.value,
                    "justification": execution.justification,
                    "trace": execution.trace.model_dump(mode="json") if execution.trace else None,
                }
            elif isolated:
                response = self._isolated_response(agent, item)
            else:
                response = None
            prompt = agent.build_prompt(item, evaluations)
            analysis.append(
                {
                    "agent": agent.name,
                    "display_name": settings.agents[agent.name].label,
                    "threshold": agent.threshold,
                    "candidate_type": agent.candidate_type.value,
                    "model": settings.model_for(agent.name),
                    "executed_in_cascade": execution is not None,
                    "response": response,
                    "prompt": prompt.model_dump(),
                    "candidates": [
                        self._evaluation_dict(agent, e) for e in evaluations[:top_k] if e.is_valid
                    ],
                    "discarded": [
                        self._evaluation_dict(agent, e) for e in evaluations if not e.is_valid
                    ],
                    "retrieved": len(evaluations),
                }
            )
        response = result.response
        row = {
            "item_id": item.item_id,
            "item_name": item.item_name,
            "status": response.status.value,
            "candidate_type": response.candidate_type.value if response.candidate_type else None,
            "candidate": response.candidate,
            "score": response.score,
        }
        label = self._golden.by_id().get(item.item_id) if item_id else None
        check = None
        if label is not None:
            check = self._evaluator.evaluate([row], {label.item_id: label}).items[0].model_dump()
        input_tokens, output_tokens = result.tokens
        return {
            "item": item.model_dump(),
            "agent_order": list(settings.orchestrator.agent_order),
            "final": response.model_dump(mode="json", exclude={"trace"}),
            "cascade": [e.model_dump(mode="json") for e in result.executions],
            "total_latency_ms": result.total_latency_ms,
            "tokens": {"input": input_tokens, "output": output_tokens},
            "cost": self._costs.of_calls(
                (e.trace.model, e.trace.input_tokens, e.trace.output_tokens)
                for e in result.executions
                if e.trace and e.trace.model
            ).model_dump(),
            "error_message": result.error_message,
            "analysis": analysis,
            "golden": label.model_dump(mode="json") if label else None,
            "check": check,
        }

    @staticmethod
    def _isolated_response(agent: CatalogMatchAgent, item: BudgetItem) -> dict[str, Any]:
        """Resposta de um agente consultado fora da cascata (falha técnica vira ERROR).

        Args:
            agent: Agente a consultar.
            item: Item testado.

        Returns:
            Status, justificativa e rastro da decisão.
        """
        try:
            answer = agent.match(item)
        # Captura ampla de propósito, como no orquestrador: falha do provedor vira ERROR.
        except Exception as exc:
            return {
                "status": "ERROR",
                "justification": f"{type(exc).__name__}: {exc}",
                "trace": None,
            }
        return {
            "status": answer.status.value,
            "justification": answer.justification,
            "trace": answer.trace.model_dump(mode="json") if answer.trace else None,
        }

    @staticmethod
    def _evaluation_dict(agent: CatalogMatchAgent, e: CandidateEvaluation) -> dict[str, Any]:
        """Candidato avaliado em formato JSON (busca + regras do catálogo).

        Args:
            agent: Agente dono da KB.
            e: Avaliação do candidato.

        Returns:
            Código, nome, unidade, posição e scores da busca, score e regra (ou descarte).
        """
        r = e.retrieval
        return {
            "code": e.reference.code,
            "technical_name": e.reference.technical_name,
            "unit": e.reference.unit,
            "rank": r.rank,
            "retrieval_score": r.score,
            "lexical_score": r.lexical_score,
            "semantic_score": r.semantic_score,
            "score": e.score,
            "rule": e.rule,
            "discard_reason": e.discard_reason,
            "above_threshold": e.is_valid and e.score >= agent.threshold,
        }

    # -- Execução em lote --------------------------------------------------------------

    def run_batch(
        self,
        params: RunParameters | None = None,
        csv_text: str | None = None,
        save: bool | None = None,
    ) -> dict[str, Any]:
        """Executa o lote, avalia contra o gabarito e compara com a última execução gravada.

        Espera o lote inteiro terminar. O painel usa `start_batch_job`, que roda em
        segundo plano e mostra a fila item a item.

        Args:
            params: Ordem, limiares e modelo da execução. None mantém o TOML.
            csv_text: Conteúdo de um CSV de itens enviado pelo painel. None usa o CSV
                de entrada configurado.
            save: Se True, grava a execução no histórico (e ela passa a ser a última,
                mostrada na Visão geral). Só é permitido com o CSV configurado. None
                grava as execuções do CSV configurado e não grava as de CSV enviado.

        Returns:
            Linhas, métricas operacionais, avaliação, custo, diferenças em relação à
            última execução gravada e os metadados da execução gravada (quando `save`).

        Raises:
            ValueError: Se pedir para gravar o resultado de um CSV enviado.
            DatasetValidationError: Se o CSV não atender ao contrato mínimo.
            MissingCredentialsError: Falta credencial do LLM escolhido.
        """
        batch = self._prepare_batch(params, csv_text, save)
        df_results = batch.pipeline.run(batch.df_items, run_id=batch.run_id)
        return self._complete_batch(batch, df_results)

    def start_batch_job(
        self,
        params: RunParameters | None = None,
        csv_text: str | None = None,
        save: bool | None = None,
        *,
        labels: Mapping[str, GoldenLabel] | None = None,
        source: str | None = None,
        on_done: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """Inicia o lote em segundo plano e devolve a fila (todos os itens "na fila").

        Erros de entrada (CSV inválido, credencial ausente, outro lote em andamento)
        aparecem aqui, antes de começar.

        Args:
            params: Ordem, limiares e modelo da execução. None mantém o TOML.
            csv_text: CSV de itens enviado pelo painel; None usa o configurado.
            save: Como em `run_batch`.
            labels: Referência da conferência; None usa o gabarito do painel.
            source: Nome da origem dos itens, para exibição (None usa a do CSV).
            on_done: Recebe o resultado quando o lote termina sem interrupção.

        Returns:
            Estado inicial do lote (`snapshot`).

        Raises:
            ValueError: Entrada inválida (ver `run_batch`).
            RuntimeError: Já há um lote em andamento.
        """
        batch = self._prepare_batch(params, csv_text, save)
        batch = replace(batch, labels=labels, source=source or batch.source)
        loader = BudgetItemLoader(batch.settings.dataset)
        id_column, name_column = loader.required_columns
        unit_column = loader.unit_column
        items = [
            {
                "item_id": str(row.get(id_column, "")),
                "item_name": str(row.get(name_column, "")),
                "unit": (str(row.get(unit_column, "")) or None) if unit_column else None,
            }
            for _, row in batch.df_items.iterrows()
        ]
        reference = self._labels_of(batch)

        def verdict_of(row: Mapping[str, Any]) -> str:
            label = reference.get(str(row["item_id"]))
            if label is None:
                return "UNLABELED"
            return self._evaluator.evaluate([row], {label.item_id: label}).items[0].verdict.value

        def cost_of(row: Mapping[str, Any]) -> dict[str, Any]:
            return self._costs.of_rows([row]).model_dump()

        def work(job: BatchJob) -> None:
            df_results = batch.pipeline.run(batch.df_items, run_id=batch.run_id, progress=job)
            if job.should_stop():
                # Interrompido: mostra o que já foi analisado, mas não entra no histórico.
                partial = replace(batch, save=False)
                job.finish(CANCELLED, result=self._complete_batch(partial, df_results))
            else:
                result = self._complete_batch(batch, df_results)
                if on_done is not None:
                    on_done(result)
                job.finish(DONE, result=result)

        return self._jobs.start(BatchJob(items, verdict_of, cost_of), work).snapshot()

    def batch_job(self, job_id: str | None = None) -> dict[str, Any] | None:
        """Estado de um lote em segundo plano (padrão: o mais recente).

        Args:
            job_id: ID do lote; None devolve o mais recente.

        Returns:
            Estado do lote, ou None se não houver.
        """
        job = self._jobs.get(job_id) if job_id else self._jobs.latest()
        return job.snapshot() if job else None

    def cancel_batch_job(self, job_id: str) -> dict[str, Any] | None:
        """Pede a interrupção do lote (o item em análise termina; os seguintes não começam).

        Args:
            job_id: ID do lote.

        Returns:
            Estado do lote, ou None se ele não existir.
        """
        job = self._jobs.get(job_id)
        if job is None:
            return None
        job.cancel()
        return job.snapshot()

    def _prepare_batch(
        self, params: RunParameters | None, csv_text: str | None, save: bool | None
    ) -> BatchRun:
        """Valida a entrada e monta o pipeline do lote (sem chamar o modelo).

        Args:
            params: Sobrescritas da execução.
            csv_text: CSV enviado pelo painel, ou None.
            save: Salvar no histórico (None = só as execuções do CSV configurado).

        Returns:
            Lote pronto para rodar.

        Raises:
            ValueError: Pedido para salvar o resultado de um CSV enviado.
            DatasetValidationError: CSV fora do contrato.
            MissingCredentialsError: Falta credencial do LLM escolhido.
        """
        if save is None:
            save = csv_text is None
        if save and csv_text is not None:
            raise ValueError(
                "só é possível salvar no histórico o resultado do CSV de entrada configurado"
            )
        settings = self.effective_settings(params)
        loader = BudgetItemLoader(settings.dataset)
        if csv_text is None:
            df_items = loader.load(settings.paths.input_csv)
            source = _relative(settings.paths.input_csv)
        else:
            df_items = pd.read_csv(
                io.StringIO(csv_text),
                sep=settings.dataset.separator,
                dtype=str,
                keep_default_na=False,
            )
            loader.validate(df_items)
            source = "CSV enviado pelo painel"
        pipeline = BatchInferencePipeline(
            orchestrator=AgentOrchestrator(AgentFactory(settings).create_chain()),
            pipeline_version=settings.pipeline.version,
            dataset_settings=settings.dataset,
            executed_agents_separator=settings.orchestrator.executed_agents_separator,
        )
        return BatchRun(
            settings=settings,
            df_items=df_items,
            source=source,
            pipeline=pipeline,
            save=save,
            run_id=uuid.uuid4().hex,
            baseline=self._read_saved_results(),
        )

    def _labels_of(self, batch: BatchRun) -> Mapping[str, GoldenLabel]:
        """Referência usada para conferir o lote (padrão: o gabarito do painel).

        Args:
            batch: Lote preparado.

        Returns:
            Rótulos por ID do item.
        """
        return self._golden.by_id() if batch.labels is None else batch.labels

    def _complete_batch(self, batch: BatchRun, df_results: pd.DataFrame) -> dict[str, Any]:
        """Avalia, compara, calcula o custo e (se pedido) grava o lote no histórico.

        Args:
            batch: Lote preparado.
            df_results: Resultado do pipeline.

        Returns:
            Resultado completo do lote para o painel.
        """
        settings = batch.settings
        rows = dataframe_to_rows(df_results)
        saved_run = None
        if batch.save and not df_results.empty:
            saved_run = self._manifest_dict(
                self._history.save(df_results, settings, source="painel")
            )
        cost = self._costs.of_rows(rows)
        logger.info(
            "Custo estimado do lote {run}: US$ {usd:.4f}{unpriced}",
            run=batch.run_id[:8],
            usd=cost.usd,
            unpriced=f" (sem preço: {', '.join(cost.unpriced_models)})"
            if cost.unpriced_models
            else "",
            event="batch_cost",
        )
        return {
            "run_id": rows[0]["run_id"] if rows else batch.run_id,
            "source": batch.source,
            "models": {
                name: settings.model_for(name) for name in settings.orchestrator.agent_order
            },
            "agent_order": list(settings.orchestrator.agent_order),
            "thresholds": {name: a.threshold for name, a in settings.agents.items()},
            "rows": rows,
            "metrics": self._metrics.calculate(df_results).model_dump(),
            "evaluation": self._evaluator.evaluate(rows, self._labels_of(batch)).model_dump(),
            "cost": cost.model_dump(),
            "diff": self._diff(rows, batch.baseline),
            "saved_run": saved_run,
        }

    @staticmethod
    def _diff(rows: Sequence[Mapping[str, Any]], baseline: pd.DataFrame | None) -> dict[str, Any]:
        """Diferenças por item entre uma execução e outra de referência.

        Args:
            rows: Linhas da execução atual.
            baseline: Linhas da execução de referência, ou None.

        Returns:
            `available=False` sem resultado gravado comparável; senão, os itens
            alterados (com valores antes/depois) e os itens novos.
        """
        if baseline is None or baseline.empty or "item_id" not in baseline.columns:
            return {"available": False, "changed": [], "new_items": []}
        before = {str(row["item_id"]): row for row in dataframe_to_rows(baseline)}
        changed, new_items = [], []
        for row in rows:
            item_id = str(row["item_id"])
            previous = before.get(item_id)
            if previous is None:
                new_items.append(item_id)
                continue
            fields = {
                column: {"before": previous.get(column), "after": row.get(column)}
                for column in DIFF_COLUMNS
                if not _same(previous.get(column), row.get(column))
            }
            if fields:
                changed.append(
                    {"item_id": item_id, "item_name": row.get("item_name"), "fields": fields}
                )
        return {
            "available": True,
            "baseline_run_id": next(iter(before.values())).get("run_id"),
            "changed": changed,
            "new_items": new_items,
        }

    # -- Gabarito ----------------------------------------------------------------------

    def golden_labels(self) -> dict[str, Any]:
        """Gabarito atual.

        Returns:
            Caminho do CSV e os rótulos.
        """
        return {
            "path": _relative(self._golden.path),
            "labels": [label.model_dump(mode="json") for label in self._golden.load()],
        }

    def upsert_label(self, label: GoldenLabel) -> dict[str, Any]:
        """Inclui ou atualiza o rótulo de um item.

        Args:
            label: Rótulo validado.

        Returns:
            O rótulo gravado.
        """
        return self._golden.upsert(label).model_dump(mode="json")
