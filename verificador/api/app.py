"""API HTTP do painel web do Golden Dataset (FastAPI).

Rotas em `/api/*`. Se o build do frontend existir em `web/dist`, ele é servido na
raiz, e o painel inteiro roda num único processo (`python -m verificador.api`).
"""

from __future__ import annotations

import base64
import binascii
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from verificador.agents import MissingCredentialsError
from verificador.api.service import PanelService, RunParameters
from verificador.config import PROJECT_ROOT, AppSettings, load_settings
from verificador.golden import GoldenLabel
from verificador.models.schemas import CandidateType, MatchStatus
from verificador.pipelines import (
    DatasetValidationError,
    ResultsFileError,
    results_template_xlsx,
)
from verificador.providers import ProviderError

WEB_DIST = PROJECT_ROOT / "web" / "dist"
GUIDE = PROJECT_ROOT / "docs" / "guia" / "index.html"
XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class RunOptions(BaseModel):
    """Sobrescritas comuns ao teste de item e ao lote."""

    agent_order: list[str] | None = None
    thresholds: dict[str, float] = Field(default_factory=dict)
    model: str | None = Field(default=None, description='"provedor:modelo" para todos os agentes')

    def params(self) -> RunParameters:
        """Converte o corpo da requisição nas sobrescritas do serviço.

        Returns:
            Sobrescritas validadas (ordem vazia mantém a do TOML).
        """
        return RunParameters(
            agent_order=tuple(self.agent_order) if self.agent_order else None,
            thresholds=self.thresholds,
            model=self.model or None,
        )


class TestItemRequest(RunOptions):
    """Item avulso a testar na cascata."""

    item_name: str = Field(min_length=1)
    unit: str | None = None
    item_id: str | None = None
    top_k: int = Field(default=5, ge=1, le=50)
    isolated: bool = Field(default=True, description="consulta também os agentes fora da cascata")


class RunRequest(RunOptions):
    """Execução do lote pelo painel."""

    csv_text: str | None = None
    save: bool | None = Field(
        default=None,
        description="salva no histórico; None = só as execuções do CSV configurado",
    )


class ImportRunRequest(BaseModel):
    """Envio do arquivo de resultados de uma execução feita fora do painel."""

    content_base64: str = Field(max_length=30_000_000, description="arquivo em base64")
    filename: str = Field(min_length=1, max_length=255, description="define o formato")


class SearchRequest(BaseModel):
    """Busca direta nas KBs (retrieval + regras, sem LLM)."""

    query: str = Field(min_length=1)
    unit: str | None = None
    top_k: int = Field(default=5, ge=1, le=50)


class LabelRequest(BaseModel):
    """Rótulo do gabarito enviado pelo painel (o ID vem da URL)."""

    item_name: str = Field(min_length=1)
    unit: str | None = None
    expected_status: MatchStatus
    expected_candidate_type: CandidateType | None = None
    expected_candidate: str | None = None
    notes: str | None = None


def create_app(settings: AppSettings | None = None, web_dist: Path | None = WEB_DIST) -> FastAPI:
    """Cria a aplicação FastAPI do painel.

    Args:
        settings: Configuração base. None carrega o TOML.
        web_dist: Diretório do build do frontend servido na raiz. None não serve.

    Returns:
        Aplicação pronta para o uvicorn.
    """
    service = PanelService(settings or load_settings())
    app = FastAPI(
        title="Painel do Golden Dataset — Verificador Inteligente",
        version=service.settings.pipeline.version,
    )
    # Em desenvolvimento o Vite roda em outra porta (o proxy dele já cobre /api,
    # mas o CORS permite chamar a API direto também).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(ValidationError)
    async def _validation_error(_: Request, exc: ValidationError) -> JSONResponse:
        """Erro de validação do Pydantic vira 422 com mensagens legíveis."""
        messages = [
            f"{'.'.join(map(str, e['loc']))}: {e['msg'].removeprefix('Value error, ')}".lstrip(": ")
            for e in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": "; ".join(messages)})

    @app.exception_handler(DatasetValidationError)
    async def _dataset_error(_: Request, exc: DatasetValidationError) -> JSONResponse:
        """CSV de itens fora do contrato vira 422."""
        return JSONResponse(status_code=422, content={"detail": f"CSV inválido: {exc}"})

    @app.exception_handler(MissingCredentialsError)
    async def _credentials_error(_: Request, exc: MissingCredentialsError) -> JSONResponse:
        """Falta de credencial do provedor vira 422 com a orientação."""
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(ProviderError)
    async def _provider_error(_: Request, exc: ProviderError) -> JSONResponse:
        """Falha do provedor de LLM fora da cascata vira 502."""
        return JSONResponse(status_code=502, content={"detail": f"provedor de LLM: {exc}"})

    @app.exception_handler(ValueError)
    async def _value_error(_: Request, exc: ValueError) -> JSONResponse:
        """Parâmetro inválido vira 422."""
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.get("/api/health")
    def health() -> dict[str, str]:
        """Sonda de saúde (usada pelo lançador para abrir o navegador)."""
        return {"status": "ok"}

    @app.get("/api/config")
    def config() -> dict[str, Any]:
        """Configuração exibida no painel (modo, modelos, agentes, KBs e caminhos)."""
        return service.describe()

    @app.get("/api/dataset")
    def dataset() -> dict[str, Any]:
        """Itens do CSV de entrada configurado."""
        try:
            return service.input_items()
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.get("/api/results")
    def results(run_id: str | None = None) -> dict[str, Any]:
        """Uma execução do histórico (padrão: a mais recente), com métricas e conferência."""
        try:
            return service.saved_results(run_id)
        except KeyError as exc:
            raise HTTPException(404, str(exc.args[0])) from exc

    @app.get("/api/history")
    def history() -> dict[str, Any]:
        """Histórico de execuções: métricas de cada uma e a predição de cada item."""
        return service.history()

    @app.get("/api/history/import/template")
    def import_template() -> Response:
        """Modelo de planilha (.xlsx) para importar uma execução feita fora do painel."""
        return Response(
            results_template_xlsx(),
            media_type=XLSX_MEDIA_TYPE,
            headers={"Content-Disposition": 'attachment; filename="modelo_execucao.xlsx"'},
        )

    @app.post("/api/history/import")
    def import_run(body: ImportRunRequest) -> dict[str, Any]:
        """Grava no histórico uma execução feita fora do painel (planilha, CSV ou JSON)."""
        try:
            data = base64.b64decode(body.content_base64, validate=True)
        except binascii.Error as exc:
            raise HTTPException(400, "conteúdo do arquivo inválido (base64)") from exc
        try:
            return service.import_run(data, body.filename)
        except ResultsFileError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/history/compare")
    def compare(run_id: str, baseline_id: str) -> dict[str, Any]:
        """Itens que mudaram entre duas execuções do histórico."""
        try:
            return service.compare(run_id, baseline_id)
        except KeyError as exc:
            raise HTTPException(404, str(exc.args[0])) from exc

    @app.post("/api/test-item")
    def test_item(body: TestItemRequest) -> dict[str, Any]:
        """Roda a cascata para um item e devolve a análise de cada agente."""
        return service.test_item(
            item_name=body.item_name,
            unit=body.unit,
            item_id=body.item_id,
            params=body.params(),
            top_k=body.top_k,
            isolated=body.isolated,
        )

    @app.post("/api/runs")
    def run(body: RunRequest) -> dict[str, Any]:
        """Executa o lote, confere com o gabarito e compara com a última execução gravada."""
        return service.run_batch(params=body.params(), csv_text=body.csv_text, save=body.save)

    @app.post("/api/runs/jobs")
    def start_job(body: RunRequest) -> dict[str, Any]:
        """Inicia o lote em segundo plano; o painel acompanha a fila item a item."""
        try:
            return service.start_batch_job(
                params=body.params(), csv_text=body.csv_text, save=body.save
            )
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/api/runs/jobs/latest")
    def latest_job() -> dict[str, Any]:
        """Lote mais recente (o em andamento, se houver); `status: none` se nenhum."""
        return service.batch_job() or {"status": "none"}

    @app.get("/api/runs/jobs/{job_id}")
    def job(job_id: str) -> dict[str, Any]:
        """Estado de um lote: fila, progresso, custo parcial e, ao fim, o resultado."""
        snapshot = service.batch_job(job_id)
        if snapshot is None:
            raise HTTPException(404, f"lote {job_id} não encontrado")
        return snapshot

    @app.post("/api/runs/jobs/{job_id}/cancel")
    def cancel_job(job_id: str) -> dict[str, Any]:
        """Interrompe o lote depois do item em análise."""
        snapshot = service.cancel_batch_job(job_id)
        if snapshot is None:
            raise HTTPException(404, f"lote {job_id} não encontrado")
        return snapshot

    @app.get("/api/golden")
    def golden() -> dict[str, Any]:
        """Gabarito atual."""
        return service.golden_labels()

    @app.put("/api/golden/{item_id}")
    def upsert_label(item_id: str, body: LabelRequest) -> dict[str, Any]:
        """Inclui ou atualiza o rótulo de um item no gabarito."""
        label = GoldenLabel(item_id=item_id, **body.model_dump())
        return service.upsert_label(label)

    @app.delete("/api/golden/{item_id}")
    def delete_label(item_id: str) -> dict[str, bool]:
        """Remove o rótulo de um item do gabarito."""
        if not service.golden.delete(item_id):
            raise HTTPException(404, f"item {item_id} não está no gabarito")
        return {"deleted": True}

    @app.get("/api/knowledge-bases")
    def knowledge_bases() -> list[dict[str, Any]]:
        """KBs publicadas, com proveniência e itens enriquecidos."""
        return service.knowledge_bases()

    @app.post("/api/knowledge-bases/rebuild")
    def rebuild_knowledge_bases() -> list[dict[str, Any]]:
        """Roda o Knowledge Builder de novo sobre as bases de origem."""
        return service.rebuild_knowledge_bases()

    @app.post("/api/search")
    def search(body: SearchRequest) -> list[dict[str, Any]]:
        """Busca um texto em todas as KBs (retrieval + regras do catálogo, sem LLM)."""
        return service.search(body.query, body.unit, body.top_k)

    @app.get("/guia", include_in_schema=False)
    def guide() -> FileResponse:
        """Guia do produto em HTML (docs/guia/index.html)."""
        if not GUIDE.exists():
            raise HTTPException(404, "guia não encontrado em docs/guia/index.html")
        return FileResponse(GUIDE)

    if web_dist is not None and (web_dist / "index.html").exists():
        _mount_frontend(app, web_dist)
    return app


def _mount_frontend(app: FastAPI, web_dist: Path) -> None:
    """Serve o build do React na raiz, com fallback para o `index.html` (SPA).

    Args:
        app: Aplicação FastAPI.
        web_dist: Diretório com o build do Vite.
    """
    app.mount("/assets", StaticFiles(directory=web_dist / "assets"), name="assets")
    index = web_dist / "index.html"

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        """Arquivo estático do build ou o `index.html` (rotas do React)."""
        if path.startswith("api/"):
            raise HTTPException(404, "rota da API inexistente")
        candidate = (web_dist / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(web_dist.resolve()):
            return FileResponse(candidate)
        return FileResponse(index)
