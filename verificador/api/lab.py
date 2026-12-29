"""Rotas e serviço do Golden Lab: auditar, congelar e testar um Golden Dataset.

Também entrega o kit de scripts (`scripts/golden_lab/`), que faz os mesmos sete passos
fora do painel.

Há três formas de testar uma versão: um agente criado no painel (com LLM), a linha de base sem
LLM, que serve de piso, e as respostas de um sistema externo, enviadas em CSV.

O rascunho vive no navegador; o servidor audita, congela as versões e roda os testes. A
resposta esperada nunca chega ao sistema testado: ele recebe só ID, texto e contexto.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from dataclasses import asdict
from pathlib import Path
from typing import Any, TypeVar

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from verificador.api.runs import (
    ANALYZING,
    CANCELLED,
    DONE,
    FINISHED,
    JobRegistry,
    TestJob,
)
from verificador.config import PROJECT_ROOT, AppSettings
from verificador.golden.genai import ERROR, KINDS, score_case
from verificador.golden.lab import LabAudit, LabAuditor, LabDraft, LabSplit
from verificador.golden.lab_kit import KIT_STEPS, KitRun, LabKit, workspace_files
from verificador.golden.lab_store import (
    LabTester,
    LabUsage,
    LabVersion,
    LabVersionStore,
    write_table,
)
from verificador.llm import LlmClient
from verificador.pricing import CostEstimator
from verificador.task_agents import (
    AgentAnswer,
    AgentConfig,
    AgentContext,
    AgentRunner,
    AgentStore,
    ContentJudge,
    require_credentials,
    usage_of,
)

_T = TypeVar("_T")

EXAMPLES = PROJECT_ROOT / "data" / "golden" / "lab_examples"
BASELINE = "Linha de base (sem LLM)"
MAX_ANSWERS_CHARS = 20_000_000


class LabTestRequest(BaseModel):
    """Conjunto a testar."""

    split: LabSplit = LabSplit.HOLDOUT


class AgentTestRequest(LabTestRequest):
    """Agente a testar e, nas respostas em texto livre, o LLM que confere o conteúdo."""

    agent_id: str = Field(min_length=1)
    judge_model: str | None = Field(default=None, max_length=200)


class LabAnswersRequest(BaseModel):
    """Respostas de um sistema externo para um conjunto da versão."""

    split: LabSplit = LabSplit.HOLDOUT
    system: str = Field(min_length=1, max_length=200, description="nome do sistema testado")
    csv_text: str = Field(min_length=1, max_length=MAX_ANSWERS_CHARS)


class GoldenLabService:
    """Operações do lab: construir, congelar e testar."""

    def __init__(
        self,
        settings: AppSettings,
        agents: AgentStore,
        client: LlmClient,
        examples: Path = EXAMPLES,
    ) -> None:
        """Prepara o armazenamento das versões e a fila de testes.

        Args:
            settings: Configuração (pastas, provedores e preços).
            agents: Agentes salvos.
            client: Cliente de LLM.
            examples: Pasta com um rascunho didático por tipo de caso.
        """
        self._settings = settings
        self._agents = agents
        self._client = client
        self._examples = examples
        self._costs = CostEstimator(settings.llm)
        self._store = LabVersionStore(settings.paths.golden_lab_dir)
        self._tester = LabTester()
        self._auditor = LabAuditor()
        self._kit = LabKit()
        self._jobs = JobRegistry()

    @staticmethod
    def kinds() -> list[dict[str, Any]]:
        """Tipos de caso, com classes, textos de apoio e regra de avaliação."""
        return [asdict(kind) for kind in KINDS.values()]

    def example(self, kind: str) -> LabDraft:
        """Rascunho didático, com problemas deixados de propósito para resolver.

        Args:
            kind: Tipo de caso.

        Returns:
            Rascunho do tipo.

        Raises:
            KeyError: Se o tipo não existir.
        """
        if kind not in KINDS:
            raise KeyError(f"tipo de caso desconhecido: {kind}")
        path = self._examples / f"{kind}.json"
        return LabDraft.model_validate_json(path.read_text(encoding="utf-8"))

    def audit(self, draft: LabDraft) -> LabAudit:
        """Confere o rascunho nos seis controles.

        Args:
            draft: Rascunho, completo ou não.

        Returns:
            Controles, pendências e concordância.
        """
        return self._auditor.audit(draft)

    def kit(self) -> dict[str, Any]:
        """Passos do kit de scripts, com os comandos e o código de cada arquivo."""
        return {
            "steps": [step.model_dump(mode="json") for step in KIT_STEPS],
            "files": [file.model_dump(mode="json") for file in self._kit.files()],
        }

    def run_script(self, step: int, draft: LabDraft) -> KitRun:
        """Executa o script de um passo com o rascunho, numa pasta temporária.

        Args:
            step: Número do passo.
            draft: Rascunho enviado pelo navegador.

        Returns:
            Saída do script e arquivos que ele gerou.
        """
        return self._kit.run(step, workspace_files(draft))

    def kit_archive(self, draft: LabDraft) -> bytes:
        """Zip com os scripts, o exemplo e o rascunho nos arquivos que eles leem.

        Args:
            draft: Rascunho enviado pelo navegador; em branco, vai só o kit.

        Returns:
            Conteúdo do zip.
        """
        return self._kit.archive(workspace_files(draft))

    def freeze(self, draft: LabDraft) -> dict[str, Any]:
        """Audita de novo e congela o rascunho como uma versão nova.

        Args:
            draft: Rascunho enviado pelo navegador.

        Returns:
            Versão gravada, como em `version`.
        """
        return self.version(self._store.freeze(draft, self.audit(draft)).version)

    def versions(self) -> list[dict[str, Any]]:
        """Resumo das versões congeladas, da mais recente para a mais antiga."""
        result = []
        for name in self._store.names():
            try:
                frozen = self._store.load(name)
            except ValueError as exc:  # hash divergente ou arquivo ilegível
                result.append({"version": name, "error": str(exc)})
                continue
            result.append(
                {
                    "version": name,
                    "error": None,
                    "kind": frozen.task.kind,
                    "question": frozen.task.question,
                    "owner": frozen.task.owner,
                    "frozen_at": frozen.frozen_at.isoformat(),
                    "sha256": frozen.sha256,
                    "cases": len(frozen.cases),
                    "tests": len(self._store.tests(name)),
                }
            )
        return result

    def version(self, name: str) -> dict[str, Any]:
        """Versão completa, com a pasta e os testes.

        Args:
            name: Nome da versão.

        Returns:
            Dicionário serializável em JSON.
        """
        frozen = self._store.load(name)
        folder = self._store.root / name
        try:
            path = folder.relative_to(PROJECT_ROOT).as_posix()
        except ValueError:
            path = str(folder)
        return {
            **frozen.model_dump(mode="json"),
            "path": path,
            "tests": [t.model_dump(mode="json") for t in self._store.tests(name)],
        }

    def frozen(self, name: str) -> LabVersion:
        """Versão congelada, com o hash conferido.

        Args:
            name: Nome da versão.

        Returns:
            Versão.

        Raises:
            KeyError: Se a versão não existir.
        """
        return self._store.load(name)

    def tests(self) -> list[dict[str, Any]]:
        """Testes de todas as versões, do mais recente para o mais antigo, sem os casos."""
        result = []
        for version in self.versions():
            if version["error"]:
                continue
            for report in self._store.tests(version["version"]):
                result.append(
                    {
                        **report.model_dump(mode="json", exclude={"items"}),
                        "kind": version["kind"],
                        "question": version["question"],
                    }
                )
        return sorted(result, key=lambda r: r["executed_at"], reverse=True)

    def test_baseline(self, name: str, request: LabTestRequest) -> dict[str, Any]:
        """Testa a linha de base do kit, sem LLM e sem custo.

        Args:
            name: Versão congelada.
            request: Conjunto a testar.

        Returns:
            Relatório gravado.
        """
        frozen = self._store.load(name)
        outputs = self._tester.baseline(frozen, request.split)
        return self._record(frozen, request.split, outputs, method="baseline", system=BASELINE)

    def inputs(self, name: str, split: LabSplit) -> bytes:
        """CSV com as entradas de um conjunto, sem a referência.

        Args:
            name: Versão congelada.
            split: Conjunto a responder.

        Returns:
            Conteúdo do CSV, com as colunas de resposta em branco.
        """
        frozen = self._store.load(name)
        cases = self._tester.cases_of(frozen, split)
        return write_table(
            ("id", "text", "context", "label", "answer", "sources", "verdict"),
            [(c.id, c.text, c.context, "", "", "", "") for c in cases],
        )

    def test_answers(self, name: str, request: LabAnswersRequest) -> dict[str, Any]:
        """Avalia as respostas que a pessoa gerou com o próprio sistema.

        Args:
            name: Versão congelada.
            request: Conjunto, nome do sistema e CSV das respostas.

        Returns:
            Relatório gravado.
        """
        frozen = self._store.load(name)
        outputs = self._tester.read_answers(frozen, request.split, request.csv_text)
        return self._record(
            frozen, request.split, outputs, method="upload", system=request.system.strip()
        )

    def _record(
        self,
        frozen: LabVersion,
        split: LabSplit,
        outputs: Mapping[str, Any],
        *,
        method: str,
        system: str,
        **details: Any,
    ) -> dict[str, Any]:
        """Avalia as respostas e grava o relatório na pasta da versão."""
        report = self._tester.report(
            frozen,
            split,
            outputs,
            test_id=uuid.uuid4().hex,
            method=method,
            system=system,
            **details,
        )
        self._store.save_test(report)
        return report.model_dump(mode="json")

    # -- Agentes -----------------------------------------------------------------------------

    def start_agent_test(self, name: str, request: AgentTestRequest) -> dict[str, Any]:
        """Testa um agente em segundo plano; acompanhe em `job`.

        Args:
            name: Versão congelada.
            request: Agente, conjunto e juiz.

        Returns:
            Estado inicial do teste.

        Raises:
            KeyError: Se a versão ou o agente não existir.
            ValueError: Se o agente for de outro tipo ou faltar credencial.
            RuntimeError: Se já houver um teste em andamento.
        """
        frozen, agent = self._store.load(name), self._agents.get(request.agent_id)
        judge = (request.judge_model or "").strip() or None
        self._prepare(frozen, agent, judge)
        cases = self._tester.cases_of(frozen, request.split)
        job = TestJob(
            {
                "version": name,
                "kind": frozen.task.kind,
                "split": request.split.value,
                "agent_id": agent.id,
                "agent_name": agent.name,
                "model": agent.model,
            },
            [(c.id, c.text) for c in cases],
        )

        def work(running: TestJob) -> None:
            report = self.test_agent(name, agent, request.split, judge, running)
            running.finish(DONE if report else CANCELLED, report)

        return self._jobs.start(job, work).snapshot()

    def test_agent(
        self,
        name: str,
        agent: AgentConfig,
        split: LabSplit,
        judge_model: str | None = None,
        job: TestJob | None = None,
    ) -> dict[str, Any] | None:
        """Roda o agente em todos os casos do conjunto e grava o relatório.

        Args:
            name: Versão congelada.
            agent: Agente testado.
            split: Conjunto.
            judge_model: LLM que confere o conteúdo; None usa só a conferência automática.
            job: Teste que recebe o progresso e pode interromper a execução.

        Returns:
            Relatório gravado, ou None se o teste foi interrompido.
        """
        frozen = self._store.load(name)
        runner, judge = self._prepare(frozen, agent, judge_model)
        spec, cases = frozen.task.spec(), self._tester.cases_of(frozen, split)
        references = {c.id: c.reference for c in cases if c.reference is not None}

        def review(case: Any, answer: AgentAnswer) -> AgentAnswer:
            return judge.review(spec, case, references[case.id], answer) if judge else answer

        def finished(case_id: str, answer: AgentAnswer) -> None:
            if job is None:
                return
            output, vote = answer.output, references[case_id]
            score = score_case(spec, vote.label, vote.answer or "", output)
            job.update(
                case_id,
                state=FINISHED,
                label=output.label,
                answer=output.answer,
                ok=None if vote.label == spec.abstain_label else score.ok,
                error=output.detail if output.label == ERROR else None,
                latency_ms=sum(c.latency_ms for c in answer.calls),
            )

        answers = runner.run(
            cases,
            review=review if judge else None,
            on_start=lambda i: job.update(i, state=ANALYZING) if job else None,
            on_answer=finished,
            should_stop=job.should_stop if job else lambda: False,
        )
        if len(answers) < len(cases):
            return None
        usage: LabUsage = usage_of([c for a in answers.values() for c in a.calls], self._costs)
        return self._record(
            frozen,
            split,
            {case_id: a.output for case_id, a in answers.items()},
            method="agent",
            system=f"{agent.name} ({agent.model})",
            agent=agent.model_dump(mode="json"),
            judge_model=judge_model,
            usage=usage,
        )

    def _prepare(
        self, frozen: LabVersion, agent: AgentConfig, judge_model: str | None
    ) -> tuple[AgentRunner, ContentJudge | None]:
        """Agente e juiz prontos, depois de conferir o tipo e as credenciais."""
        runner = AgentRunner(self._client, agent, AgentContext.of(frozen))
        require_credentials(self._settings, *filter(None, (agent.model, judge_model)))
        return runner, ContentJudge(self._client, judge_model) if judge_model else None

    def job(self, job_id: str | None = None) -> dict[str, Any]:
        """Estado de um teste com agente.

        Args:
            job_id: ID do teste; None devolve o mais recente.

        Returns:
            Estado para o painel.
        """
        return self._jobs.get(job_id).snapshot()

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        """Interrompe um teste depois dos casos em análise.

        Args:
            job_id: ID do teste.

        Returns:
            Estado para o painel.
        """
        job = self._jobs.get(job_id)
        job.cancel()
        return job.snapshot()


def create_lab_router(service: GoldenLabService) -> APIRouter:
    """Rotas `/api/golden-lab/*`.

    Args:
        service: Serviço do lab.

    Returns:
        Roteador a incluir na aplicação.
    """
    router = APIRouter(prefix="/api/golden-lab")

    @router.get("/kinds")
    def kinds() -> list[dict[str, Any]]:
        """Tipos de caso que o lab sabe construir e avaliar."""
        return service.kinds()

    @router.get("/example")
    def example(kind: str = "classification") -> LabDraft:
        """Rascunho didático de um tipo de caso."""
        return or_404(lambda: service.example(kind))

    @router.post("/audit")
    def audit(draft: LabDraft) -> LabAudit:
        """Saúde do rascunho nos seis controles do gate de dados (não grava nada)."""
        return service.audit(draft)

    @router.get("/scripts")
    def scripts() -> dict[str, Any]:
        """Kit de scripts: comandos e código de cada passo."""
        return service.kit()

    @router.post("/scripts/{step}/run")
    def run_script(step: int, draft: LabDraft) -> KitRun:
        """Executa o script do passo com o rascunho (só os scripts do repositório)."""
        try:
            return or_404(lambda: service.run_script(step, draft))
        except RuntimeError as exc:
            raise HTTPException(504, str(exc)) from exc

    @router.post("/kit")
    def kit(draft: LabDraft) -> Response:
        """Zip com os scripts e o rascunho pronto para usar com eles."""
        return Response(
            service.kit_archive(draft),
            media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="golden_lab.zip"'},
        )

    @router.get("/versions")
    def versions() -> list[dict[str, Any]]:
        """Versões congeladas."""
        return service.versions()

    @router.post("/versions")
    def freeze(draft: LabDraft) -> dict[str, Any]:
        """Congela o rascunho, se ele passar em todos os controles."""
        return service.freeze(draft)

    @router.get("/versions/{name}")
    def version(name: str) -> dict[str, Any]:
        """Uma versão congelada, com os testes feitos contra ela."""
        return or_404(lambda: service.version(name))

    @router.get("/tests")
    def tests() -> list[dict[str, Any]]:
        """Testes de todas as versões, com as métricas e sem a conferência caso a caso."""
        return service.tests()

    @router.post("/versions/{name}/baseline")
    def test_baseline(name: str, body: LabTestRequest) -> dict[str, Any]:
        """Testa a linha de base sem LLM (sem custo) e grava o relatório."""
        return or_404(lambda: service.test_baseline(name, body))

    @router.get("/versions/{name}/inputs")
    def inputs(name: str, split: LabSplit = LabSplit.HOLDOUT) -> Response:
        """Entradas de um conjunto, sem a referência, para rodar no seu sistema."""
        content = or_404(lambda: service.inputs(name, split))
        return Response(
            content,
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{name}_{split.value}.csv"'},
        )

    @router.post("/versions/{name}/answers")
    def test_answers(name: str, body: LabAnswersRequest) -> dict[str, Any]:
        """Avalia as respostas de um sistema externo e grava o relatório."""
        return or_404(lambda: service.test_answers(name, body))

    @router.post("/versions/{name}/agent-tests")
    def start_agent_test(name: str, body: AgentTestRequest) -> dict[str, Any]:
        """Testa um agente com LLM em segundo plano (acompanhe em `/api/golden-lab/jobs`)."""
        try:
            return or_404(lambda: service.start_agent_test(name, body))
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.get("/jobs/latest")
    def latest_job() -> dict[str, Any]:
        """Teste mais recente (o em andamento, se houver); `status: none` se nenhum."""
        try:
            return service.job()
        except KeyError:
            return {"status": "none"}

    @router.get("/jobs/{job_id}")
    def job(job_id: str) -> dict[str, Any]:
        """Estado de um teste: fila, progresso e, ao fim, o relatório."""
        return or_404(lambda: service.job(job_id))

    @router.post("/jobs/{job_id}/cancel")
    def cancel_job(job_id: str) -> dict[str, Any]:
        """Interrompe o teste depois dos casos em análise."""
        return or_404(lambda: service.cancel_job(job_id))

    return router


def or_404(call: Callable[[], _T]) -> _T:
    """Executa a operação e converte registro inexistente em 404.

    Args:
        call: Operação sem argumentos.

    Returns:
        Resultado da operação.

    Raises:
        HTTPException: 404 quando o registro não existe.
    """
    try:
        return call()
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0])) from exc
