"""Testes das rotas gerais do painel (os do lab e dos agentes têm arquivo próprio)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest


def test_config_lists_providers_for_the_picker(client: Any) -> None:
    body = client.get("/api/config").json()
    assert set(body) == {"version", "llm"}
    assert body["llm"]["model"] == "test:regras"
    providers = {p["id"]: p for p in body["llm"]["providers"]}
    assert list(providers)[:2] == ["anthropic", "openai"]
    assert "claude-opus-5-5" in providers["anthropic"]["models"]
    assert providers["stackspot"]["models"] == []
    assert providers["stackspot"]["credentials"] == [
        "STACKSPOT_CLIENT_ID",
        "STACKSPOT_CLIENT_SECRET",
        "STACKSPOT_REALM",
    ]


@pytest.mark.parametrize("path", ["/api/results", "/api/dataset", "/api/knowledge-bases"])
def test_cascade_routes_are_gone(client: Any, path: str) -> None:
    assert client.get(path).status_code == 404


def test_guide_is_served(client: Any) -> None:
    response = client.get("/guia")
    assert response.status_code == 200
    assert "Golden Dataset" in response.text


def test_panel_source_is_generic() -> None:
    """O painel não cita produto, catálogo nem cascata: serve a qualquer caso."""
    web = Path(__file__).parents[1] / "web"
    banned = re.compile(
        r"verificador inteligente|itaú|material banco|nlpu|orçamento|cascata|cat[aá]logo", re.I
    )
    sources = [web / "index.html", *(web / "src").rglob("*.ts*"), *(web / "src").rglob("*.css")]
    hits = {p.name: banned.findall(p.read_text(encoding="utf-8")) for p in sources}
    assert {name: found for name, found in hits.items() if found} == {}
