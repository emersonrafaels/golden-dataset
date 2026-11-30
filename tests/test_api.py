"""Testes da API do painel web (gabarito e saída em diretório temporário)."""

from __future__ import annotations

import base64
import warnings
from pathlib import Path

import pytest

pytest.importorskip("fastapi", reason="dependências do painel: pip install -e '.[web]'")

from verificador.api import create_app
from verificador.config import AppSettings

with warnings.catch_warnings():
    warnings.simplefilter("ignore")  # aviso de depreciação do httpx no TestClient
    from fastapi.testclient import TestClient


@pytest.fixture
def client(settings: AppSettings, tmp_path: Path) -> TestClient:
    isolated = settings.with_overrides(
        paths={"output_dir": tmp_path / "output", "golden_csv": tmp_path / "golden_labels.csv"}
    )
    return TestClient(create_app(isolated, web_dist=None))


def test_config_lists_agents_in_order(client: TestClient) -> None:
    body = client.get("/api/config").json()
    assert body["agent_order"] == ["material_banco", "nlpu_pricing", "lpu"]
    assert {a["name"]: a["candidate_type"] for a in body["agents"]} == {
        "material_banco": "MATERIAL_BANCO",
        "nlpu_pricing": "NLPU_PRICING",
        "lpu": "LPU",
    }


def test_dataset_returns_input_items(client: TestClient) -> None:
    items = client.get("/api/dataset").json()["items"]
    assert items[0] == {
        "item_id": "ORC-001",
        "item_name": 'Rack 19" 44U para sala online',
        "unit": "UN",
    }


def test_results_unavailable_before_first_saved_run(client: TestClient) -> None:
    assert client.get("/api/results").json()["available"] is False


def test_test_item_analyses_every_agent(client: TestClient) -> None:
    body = client.post(
        "/api/test-item", json={"item_name": 'Eletroduto PVC 3/4"', "unit": "M"}
    ).json()

    assert body["final"]["status"] == "FOUND"
    assert body["final"]["candidate_type"] == "NLPU_PRICING"
    assert [e["agent_name"] for e in body["cascade"]] == ["material_banco", "nlpu_pricing"]
    lpu = next(a for a in body["analysis"] if a["agent"] == "lpu")
    # A cascata parou antes, mas a análise isolada mostra que a LPU também encontraria.
    assert lpu["executed_in_cascade"] is False
    assert lpu["response"]["status"] == "FOUND"
    assert "Eletroduto" in lpu["prompt"]["user"]


def test_test_item_threshold_override(client: TestClient) -> None:
    body = client.post(
        "/api/test-item",
        json={
            "item_name": "Cabo UTP cat. 6",
            "unit": "M",
            "thresholds": {"material_banco": 1, "nlpu_pricing": 1, "lpu": 1},
        },
    ).json()
    assert body["final"]["status"] == "NOT_FOUND"


def test_run_saves_and_compares_with_golden(client: TestClient) -> None:
    label = {"item_name": "Cabo UTP cat. 6", "expected_status": "FOUND"}
    assert client.put("/api/golden/ORC-007", json=label).status_code == 422  # falta o tipo
    label["expected_candidate_type"] = "LPU"
    assert client.put("/api/golden/ORC-007", json=label).status_code == 200

    first = client.post("/api/runs", json={"save": True}).json()
    assert first["saved_run"]["source"] == "painel"
    assert first["diff"]["available"] is False
    assert first["evaluation"]["labeled"] == 1
    assert first["evaluation"]["passed"] == 1

    saved = client.get("/api/results").json()
    assert saved["available"] is True
    assert saved["run"]["run_id"] == first["run_id"]
    assert saved["metrics"]["total_items"] == 13

    # Sem "save", a execução do CSV configurado também vai para o histórico.
    second = client.post("/api/runs", json={"thresholds": {"lpu": 0.99}}).json()
    assert second["evaluation"]["failed"] == 1
    assert "ORC-007" in {c["item_id"] for c in second["diff"]["changed"]}

    history = client.get("/api/history").json()
    assert [r["run_id"] for r in history["runs"]] == [second["run_id"], first["run_id"]]
    assert history["runs"][1]["evaluation"]["accuracy"] == 1.0
    item = next(i for i in history["items"] if i["item_id"] == "ORC-007")
    assert item["runs"][first["run_id"]]["verdict"] == "PASS"
    assert item["runs"][second["run_id"]]["verdict"] == "FAIL"

    # A Visão geral abre na última; dá para escolher qualquer execução do histórico.
    assert client.get("/api/results").json()["run_id"] == second["run_id"]
    older = client.get("/api/results", params={"run_id": first["run_id"]}).json()
    assert older["evaluation"]["passed"] == 1
    assert client.get("/api/results", params={"run_id": "nao-existe"}).status_code == 404

    diff = client.get(
        "/api/history/compare",
        params={"run_id": second["run_id"], "baseline_id": first["run_id"]},
    ).json()
    assert "ORC-007" in {c["item_id"] for c in diff["changed"]}


def test_run_with_uploaded_csv(client: TestClient) -> None:
    csv_text = "item_id,item_name,unit\nX-1,Ponto de lógica,PT\n"
    body = client.post("/api/runs", json={"csv_text": csv_text}).json()
    assert body["rows"][0]["candidate_type"] == "LPU"
    assert body["saved_run"] is None  # CSV enviado não entra no histórico
    assert client.get("/api/history").json()["runs"] == []


@pytest.mark.parametrize(
    "payload, message",
    [
        ({"agent_order": ["inexistente"]}, "inexistente"),
        ({"thresholds": {"lpu": 2}}, "threshold"),
        ({"csv_text": "item_id,nome\n1,a\n"}, "CSV inválido"),
        ({"csv_text": "item_id,item_name\n1,a\n", "save": True}, "só é possível salvar"),
    ],
)
def test_run_rejects_invalid_input(client: TestClient, payload: dict, message: str) -> None:
    response = client.post("/api/runs", json=payload)
    assert response.status_code == 422
    assert message in response.json()["detail"]


def test_delete_unknown_label_is_404(client: TestClient) -> None:
    assert client.delete("/api/golden/NAO-EXISTE").status_code == 404


def test_search_runs_retrieval_on_every_knowledge_base(client: TestClient) -> None:
    body = client.post("/api/search", json={"query": "Parede removível", "unit": "M²"}).json()
    by_agent = {kb["agent"]: kb for kb in body}
    lpu = by_agent["lpu"]["candidates"]
    assert lpu[0]["code"] == "LPU-0201"
    assert lpu[0]["above_threshold"] is True
    assert by_agent["nlpu_pricing"]["candidates"] == []


def test_rebuild_publishes_knowledge_bases(client: TestClient) -> None:
    body = client.post("/api/knowledge-bases/rebuild").json()
    assert {kb["agent"] for kb in body} == {"material_banco", "nlpu_pricing", "lpu"}
    assert all(kb["up_to_date"] and kb["items"] > 0 for kb in body)


def test_model_without_credentials_is_explicit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    response = client.post(
        "/api/test-item",
        json={"item_name": "Parede removível", "model": "anthropic:claude-opus-5-5"},
    )
    assert response.status_code == 422
    assert "ANTHROPIC_API_KEY" in response.json()["detail"]


def test_guide_is_served(client: TestClient) -> None:
    response = client.get("/guia")
    assert response.status_code == 200
    assert "Match Contextual e Golden Dataset" in response.text


def test_config_lists_providers_for_the_picker(client: TestClient) -> None:
    llm = client.get("/api/config").json()["llm"]
    assert "mode" not in llm
    providers = {p["id"]: p for p in llm["providers"]}
    assert list(providers)[:2] == ["anthropic", "openai"]
    assert "claude-opus-5-5" in providers["anthropic"]["models"]
    assert providers["stackspot"]["models"] == []
    assert providers["stackspot"]["credentials"] == [
        "STACKSPOT_CLIENT_ID",
        "STACKSPOT_CLIENT_SECRET",
        "STACKSPOT_REALM",
    ]


def _wait_job(client: TestClient, job_id: str) -> dict:
    import time

    for _ in range(200):
        snapshot = client.get(f"/api/runs/jobs/{job_id}").json()
        if snapshot["status"] != "running":
            return snapshot
        time.sleep(0.05)
    raise AssertionError("o lote não terminou")


def test_batch_job_reports_the_queue_item_by_item(client: TestClient) -> None:
    label = {
        "item_name": "Cabo UTP cat. 6",
        "expected_status": "FOUND",
        "expected_candidate_type": "LPU",
    }
    assert client.put("/api/golden/ORC-007", json=label).status_code == 200

    start = client.post("/api/runs/jobs", json={}).json()
    assert start["total"] == 13 and len(start["items"]) == 13
    assert {i["state"] for i in start["items"]} <= {"pending", "running", "done"}

    final = _wait_job(client, start["job_id"])
    assert final["status"] == "done" and final["done"] == 13
    item = next(i for i in final["items"] if i["item_id"] == "ORC-007")
    assert item["state"] == "done" and item["candidate_type"] == "LPU" and item["verdict"] == "PASS"
    assert final["result"]["saved_run"]["source"] == "painel"
    assert final["result"]["cost"]["usd"] == 0  # modelo de teste não tem preço nem tokens
    assert client.get("/api/runs/jobs/latest").json()["job_id"] == start["job_id"]
    assert client.get("/api/history").json()["runs"][0]["run_id"] == final["result"]["run_id"]


def test_batch_job_validates_before_starting(client: TestClient) -> None:
    response = client.post("/api/runs/jobs", json={"csv_text": "item_id,nome\n1,a\n"})
    assert response.status_code == 422
    assert client.get("/api/runs/jobs/latest").json() == {"status": "none"}
    assert client.get("/api/runs/jobs/nao-existe").status_code == 404


def _upload(client: TestClient, data: bytes, filename: str):
    content = base64.b64encode(data).decode()
    return client.post(
        "/api/history/import", json={"content_base64": content, "filename": filename}
    )


def test_import_run_from_file(client: TestClient) -> None:
    csv_text = (
        "item_id,item_name,status,candidate_type,candidate\nORC-007,Cabo,FOUND,LPU,Cabo de rede\n"
    )
    body = _upload(client, csv_text.encode(), "fora.csv")
    assert body.status_code == 200
    run = body.json()
    assert (run["source"], run["dataset"], run["items"]) == ("arquivo", "fora.csv", 1)
    assert client.get("/api/history").json()["runs"][0]["run_id"] == run["run_id"]

    bad = _upload(client, b"a,b\n1,2\n", "x.csv")
    assert bad.status_code == 400
    assert "faltam as colunas obrigatórias" in bad.json()["detail"]
    assert _upload(client, b"x", "x.txt").status_code == 400
    not_base64 = client.post(
        "/api/history/import", json={"content_base64": "@@", "filename": "x.csv"}
    )
    assert not_base64.status_code == 400


def test_import_template_is_xlsx_accepted_by_import(client: TestClient) -> None:
    template = client.get("/api/history/import/template")
    assert template.status_code == 200
    assert "spreadsheetml" in template.headers["content-type"]
    assert "modelo_execucao.xlsx" in template.headers["content-disposition"]
    run = _upload(client, template.content, "modelo_execucao.xlsx")
    assert run.status_code == 200
    assert run.json()["items"] == 2
