"""Testes do histórico de execuções (data/output/runs)."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pandas as pd
import pytest

from verificador.config import AppSettings
from verificador.models.schemas import InferenceRecord
from verificador.pipelines import (
    ResultsFileError,
    RunHistory,
    parse_results_file,
    parse_results_text,
    results_template_xlsx,
)


def _results(run_id: str, executed_at: str, status: str = "FOUND") -> pd.DataFrame:
    return pd.DataFrame(
        {
            "item_id": ["A-1", "A-2"],
            "item_name": ["Cabo UTP cat. 6", "Taxa extra"],
            "status": [status, "NOT_FOUND"],
            "candidate_type": ["LPU" if status == "FOUND" else None, None],
            "score": [0.9 if status == "FOUND" else None, None],
            "latency_ms": [10.0, 12.0],
            "run_id": [run_id, run_id],
            "executed_at": [executed_at, executed_at],
            "pipeline_version": ["0.2.0", "0.2.0"],
        }
    )


def _history(settings: AppSettings, tmp_path: Path) -> tuple[RunHistory, AppSettings]:
    isolated = settings.with_overrides(paths={"output_dir": tmp_path / "output"})
    return RunHistory(isolated.paths), isolated


def test_save_lists_newest_first_and_keeps_latest_copy(settings, tmp_path) -> None:
    history, isolated = _history(settings, tmp_path)
    assert history.list() == [] and history.latest() is None

    old = history.save(_results("a" * 32, "2026-11-01T10:00:00+00:00"), isolated, source="main.py")
    new = history.save(
        _results("b" * 32, "2026-11-02T10:00:00+00:00", "NOT_FOUND"), isolated, source="painel"
    )

    assert [m.run_id for m in history.list()] == [new.run_id, old.run_id]
    assert history.latest() == new
    assert new.models == {n: isolated.model_for(n) for n in isolated.orchestrator.agent_order}
    assert (history.runs_dir / old.folder / "run.json").exists()
    # A cópia na raiz de output_dir é sempre a última execução.
    latest_copy = pd.read_csv(isolated.paths.output_csv)
    assert set(latest_copy["run_id"]) == {"b" * 32}
    # Cada execução continua legível, com as colunas numéricas convertidas.
    assert history.load(old)["score"].iloc[0] == 0.9
    assert history.get("aaaaaaaa") == old  # prefixo do run_id também serve


def test_import_legacy_result_once(settings, tmp_path) -> None:
    history, isolated = _history(settings, tmp_path)
    isolated.paths.output_dir.mkdir(parents=True)
    _results("c" * 32, "2026-10-01T09:00:00+00:00").to_csv(isolated.paths.output_csv, index=False)

    imported = history.import_legacy()
    assert imported is not None and imported.source == "importado"
    assert history.import_legacy() is None  # o histórico já não está vazio
    assert [m.run_id for m in history.list()] == ["c" * 32]


def test_unreadable_manifest_is_ignored(settings, tmp_path) -> None:
    history, isolated = _history(settings, tmp_path)
    history.save(_results("d" * 32, "2026-11-03T08:00:00+00:00"), isolated, source="main.py")
    broken = history.runs_dir / "quebrada"
    broken.mkdir()
    (broken / "run.json").write_text("{ não é json", encoding="utf-8")
    assert [m.run_id for m in history.list()] == ["d" * 32]


def test_import_results_fills_optional_columns(settings, tmp_path) -> None:
    history, isolated = _history(settings, tmp_path)
    text = (
        "﻿item_id;status;candidate_type;candidate;score\nX-1;found;lpu;Cabo;0,9\nX-2;NOT_FOUND;;;\n"
    )
    manifest = history.import_results(parse_results_text(text), filename="externo.csv")

    assert (manifest.source, manifest.dataset, manifest.items) == ("arquivo", "externo.csv", 2)
    assert len(manifest.run_id) == 32  # sem run_id no arquivo: ganha um novo
    df = history.load(manifest)
    assert list(df.columns[: len(InferenceRecord.column_names())]) == InferenceRecord.column_names()
    assert list(df["status"]) == ["FOUND", "NOT_FOUND"]
    assert df["latency_ms"].tolist() == [0.0, 0.0]
    assert df["score"].iloc[0] == 0.9  # "0,9" (vírgula decimal) vira número
    # A cópia da última execução (raiz de output_dir) não é tocada por um envio.
    assert not isolated.paths.output_csv.exists()


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "vazio"),
        ("item_id,candidate\nX-1,a\n", "faltam as colunas obrigatórias status"),
        ("item_id,status\nX-1,OK\n", "status inválido: OK"),
        ("item_id,status\nX-1,FOUND\n", "FOUND sem candidate_type"),
        ("item_id,status\nX-1,NOT_FOUND\nX-1,NOT_FOUND\n", "item_id repetido: X-1"),
        ("item_id,status,run_id\nX-1,NOT_FOUND,a\nX-2,NOT_FOUND,b\n", "2 execuções"),
    ],
)
def test_import_results_rejects_invalid_files(settings, tmp_path, text, message) -> None:
    history, _ = _history(settings, tmp_path)
    with pytest.raises(ResultsFileError, match=message):
        history.import_results(parse_results_text(text), filename="x.csv")


def test_import_accepts_the_catalog_names_shown_in_the_panel(settings, tmp_path) -> None:
    history, _ = _history(settings, tmp_path)
    names = {"MATERIAL_BANCO": "Catálogo A", "LPU": "Catálogo C"}
    template = parse_results_file(results_template_xlsx(names), "modelo.xlsx")
    assert template["candidate_type"].iloc[0] == "Catálogo A"
    run = history.import_results(template, filename="modelo.xlsx", catalog_names=names)
    assert history.load(run)["candidate_type"].iloc[0] == "MATERIAL_BANCO"  # grava o código
    # O código continua valendo, e o erro cita os nomes do painel.
    codes = parse_results_text("item_id,status,candidate_type\nX-1,FOUND,lpu\n")
    assert history.import_results(codes, filename="x.csv", catalog_names=names)
    wrong = parse_results_text("item_id,status,candidate_type\nX-1,FOUND,outro\n")
    with pytest.raises(ResultsFileError, match="Catálogo A"):
        history.import_results(wrong, filename="x.csv", catalog_names=names)


def test_parse_results_file_reads_xlsx_json_and_csv() -> None:
    template = parse_results_file(results_template_xlsx(), "modelo.XLSX")
    assert list(template["item_id"]) == ["ORC-001", "ORC-011"]
    assert template["score"].iloc[0] == 0.95
    assert template["candidate_type"].iloc[1] is None

    sheet = pd.DataFrame(
        {
            "Item_ID": ["X-1", None],
            "status": ["FOUND", None],
            "candidate_type": ["LPU", None],
            "input_tokens": [120.0, None],
        }
    )
    buffer = io.BytesIO()
    sheet.to_excel(buffer, index=False)
    xlsx = parse_results_file(buffer.getvalue(), "planilha.xlsx")
    assert list(xlsx["item_id"]) == ["X-1"]  # linha vazia da planilha é ignorada
    assert xlsx["input_tokens"].iloc[0] == 120

    rows = [
        {"item_id": "X-1", "status": "FOUND", "candidate_type": "LPU", "score": 0.8},
        {"item_id": "X-2", "status": "NOT_FOUND", "score": None},
    ]
    as_list = parse_results_file(json.dumps(rows).encode(), "r.json")
    as_object = parse_results_file(json.dumps({"items": rows}).encode(), "r.json")
    assert list(as_list["item_id"]) == list(as_object["item_id"]) == ["X-1", "X-2"]
    assert as_list["score"].iloc[0] == 0.8
    assert as_list["candidate_type"].iloc[1] is None

    ansi = "item_id;status\nX-1;NOT_FOUND\nX-ç;NOT_FOUND\n".encode("cp1252")
    assert list(parse_results_file(ansi, "r.csv")["item_id"]) == ["X-1", "X-ç"]


@pytest.mark.parametrize(
    ("data", "filename", "message"),
    [
        (b"item_id,status", "r.xls", "formato .xls não aceito"),
        (b"", "r.json", "vazio"),
        (b"{nada", "r.json", "não foi possível ler o JSON"),
        (b'{"rows": []}', "r.json", "lista de objetos"),
        (b"isso nao e uma planilha", "r.xlsx", "não foi possível ler a planilha"),
    ],
)
def test_parse_results_file_rejects_invalid_files(data, filename, message) -> None:
    with pytest.raises(ResultsFileError, match=message):
        parse_results_file(data, filename)


def test_import_results_rejects_run_already_in_history(settings, tmp_path) -> None:
    history, isolated = _history(settings, tmp_path)
    saved = history.save(_results("d" * 32, "2026-11-01T10:00:00+00:00"), isolated, source="painel")
    text = f"item_id,status,run_id\nX-1,NOT_FOUND,{saved.run_id}\n"
    with pytest.raises(ResultsFileError, match="já está no histórico"):
        history.import_results(parse_results_text(text), filename="x.csv")
