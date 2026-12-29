"""API HTTP do painel do Golden Dataset (FastAPI).

Rotas em `/api/*`: o Golden Lab (`verificador/api/lab.py`) e os agentes
(`verificador/api/agents.py`). Se o build do frontend existir em `web/dist`, ele é servido na
raiz, e o painel inteiro roda num único processo (`python -m verificador.api`).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from verificador.api.agents import AgentService, create_agents_router
from verificador.api.lab import GoldenLabService, create_lab_router
from verificador.config import PROJECT_ROOT, AppSettings, load_settings
from verificador.llm import LlmClient
from verificador.providers import ProviderError
from verificador.task_agents import AgentStore

WEB_DIST = PROJECT_ROOT / "web" / "dist"
GUIDE = PROJECT_ROOT / "docs" / "guia" / "index.html"
# Material oficial do Golden Lab: a referência de conteúdo do lab do painel.
GOLDEN_LAB_MATERIAL = PROJECT_ROOT / "docs" / "guia" / "golden_lab.html"


def create_app(settings: AppSettings | None = None, web_dist: Path | None = WEB_DIST) -> FastAPI:
    """Cria a aplicação FastAPI do painel.

    Args:
        settings: Configuração base. None carrega o TOML.
        web_dist: Diretório do build do frontend servido na raiz. None não serve.

    Returns:
        Aplicação pronta para o uvicorn.
    """
    settings = settings or load_settings()
    client, agents = LlmClient(settings.llm), AgentStore(settings.paths.agents_dir)
    lab = GoldenLabService(settings, agents, client)
    app = FastAPI(
        title="Painel do Golden Dataset",
        version=settings.pipeline.version,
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

    @app.exception_handler(ProviderError)
    async def _provider_error(_: Request, exc: ProviderError) -> JSONResponse:
        """Falha do provedor de LLM vira 502."""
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
        """Versão, modelo sugerido e provedores de LLM, com as credenciais que faltam."""
        return {
            "version": settings.pipeline.version,
            "llm": {
                "model": settings.llm.model,
                "default_provider": settings.llm.default_provider,
                "usd_brl": settings.llm.usd_brl,
                "providers": settings.provider_choices(),
            },
        }

    @app.get("/guia", include_in_schema=False)
    def guide() -> FileResponse:
        """Guia do produto em HTML (docs/guia/index.html)."""
        if not GUIDE.exists():
            raise HTTPException(404, "guia não encontrado em docs/guia/index.html")
        return FileResponse(GUIDE)

    @app.get("/golden-lab", include_in_schema=False)
    def golden_lab_material() -> FileResponse:
        """Material oficial do Golden Lab (docs/guia/golden_lab.html)."""
        if not GOLDEN_LAB_MATERIAL.exists():
            raise HTTPException(404, "material não encontrado em docs/guia/golden_lab.html")
        return FileResponse(GOLDEN_LAB_MATERIAL)

    app.include_router(create_lab_router(lab))
    app.include_router(create_agents_router(AgentService(settings, agents, client, lab), agents))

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
