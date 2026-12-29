"""Testes do kit de scripts do Golden Lab: linha de comando, API e paridade com o painel."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import golden_io
import pytest
import run_example
import step1_task
import step2_sample
import step3_rubric
import step4_label
import step5_adjudicate
import step6_freeze
import step7_test

pytest.importorskip("fastapi", reason="dependências do painel: pip install -e '.[web]'")

from tests.fakes import ScriptedProvider, solve
from verificador.api.lab import EXAMPLES
from verificador.golden import genai, lab
from verificador.golden.lab_kit import KIT_ROOT, KIT_STEPS, encode_file, workspace_files
from verificador.knowledge.text import TextNormalizer

LAB = "/api/golden-lab"


def _example(kind: str) -> dict:
    return json.loads((EXAMPLES / f"{kind}.json").read_text(encoding="utf-8"))


@pytest.fixture
def draft() -> dict:
    return _example("classification")


def _solve(draft: dict) -> dict:
    """Mesmas correções que o `run_example.py` faz nas planilhas."""
    return solve(draft, lab.audit_sample(lab.LabDraft.model_validate(draft).cases))


def _workspace(folder: Path, draft: dict) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name, content in workspace_files(lab.LabDraft.model_validate(draft)).items():
        (folder / name).write_bytes(encode_file(name, content))
    return folder


def _args(folder: Path, *extra: str) -> list[str]:
    return ["--dir", str(folder), *extra]


# -- Paridade com o painel ---------------------------------------------------------------


@pytest.mark.parametrize("kind", genai.KINDS)
def test_example_folder_matches_the_panel_example(client: Any, kind: str) -> None:
    # O zip de um rascunho traz os arquivos que o painel gera para ele.
    draft = client.get(f"{LAB}/example", params={"kind": kind}).json()
    package = zipfile.ZipFile(io.BytesIO(client.post(f"{LAB}/kit", json=draft).content))
    prefix = "golden_lab/meu_golden/"
    generated = {
        n.removeprefix(prefix): package.read(n).decode("utf-8-sig").splitlines()
        for n in package.namelist()
        if n.startswith(prefix)
    }
    versioned = {
        p.name: p.read_text(encoding="utf-8-sig").splitlines()
        for p in (KIT_ROOT / "examples" / kind).iterdir()
    }
    assert generated == versioned


@pytest.mark.parametrize("solved", [False, True])
@pytest.mark.parametrize("kind", genai.KINDS)
def test_gate_agrees_with_the_panel(tmp_path: Path, kind: str, solved: bool) -> None:
    draft = _example(kind)
    if solved:
        _solve(draft)
    folder = _workspace(tmp_path / "w", draft)
    task = golden_io.read_task(folder)
    cases = golden_io.load_cases(folder, task)
    panel = lab.LabAuditor().audit(lab.LabDraft.model_validate(draft))

    controls = step6_freeze.audit_dataset(folder, task, cases)
    assert {c.id: c.ok for c in controls} == {c.id: c.ok for c in panel.controls}
    assert all(c.ok for c in controls) is solved
    kappa = step5_adjudicate.cohen_kappa(step5_adjudicate.label_pairs(cases))
    assert kappa is not None
    assert kappa[2] == pytest.approx(panel.agreement.kappa)
    sample = step5_adjudicate.audit_sample(c.id for c in cases)
    assert tuple(sample) == panel.audit_sample
    assert [c.id for c in cases if c.in_conflict] == list(panel.conflicts)
    if task.scorer not in ("exact", "scale"):
        assert step5_adjudicate.item_agreement(cases) == pytest.approx(panel.agreement.items)


@pytest.mark.parametrize("kind", genai.KINDS)
def test_decision_agrees_with_the_panel(client: Any, tmp_path: Path, kind: str) -> None:
    draft = _solve(_example(kind))
    assert client.post(f"{LAB}/versions", json=draft).status_code == 200
    panel = client.post(f"{LAB}/versions/v1/baseline", json={}).json()

    folder = _workspace(tmp_path / "w", draft)
    assert step6_freeze.main(_args(folder)) == 0
    step7_test.main(_args(folder, "--system", "system_example.py"))
    report = json.loads(next((folder / "versions/v1/tests").glob("*.json")).read_text("utf-8"))

    same = ("decision", "critical_errors", "technical_errors", "abstained_accepted", "suites")
    assert {k: report[k] for k in same} == {k: panel[k] for k in same}
    assert [i["ok"] for i in report["items"]] == [i["ok"] for i in panel["items"]]


def test_normalization_matches_the_package() -> None:
    for text in ('Rack 19" 12U', "Câmera  DOME", "Tomada 2P+T", "m²"):
        assert golden_io.normalize(text) == TextNormalizer.normalize(text)


# -- Linha de comando --------------------------------------------------------------------


@pytest.mark.parametrize("kind", genai.KINDS)
def test_run_example_walks_every_kind(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    assert run_example.main(_args(tmp_path / "demo", "--kind", kind)) == 0
    output = capsys.readouterr().out
    assert "✓ Versão congelada" in output and "Erros impeditivos" in output
    assert "  ! " not in output  # nenhuma falha técnica


def test_run_example_shows_the_gate_blocking_a_leak(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_example.main(_args(tmp_path / "demo", "--kind", "comparison")) == 0
    output = capsys.readouterr().out
    assert "✕ Vazamento entre conjuntos" in output
    assert "✓ Versão congelada" in output
    assert "✕ BLOQUEAR" in output


def test_new_project_from_scratch(tmp_path: Path) -> None:
    """Tarefa genérica, do modelo vazio à aprovação, como em outro projeto."""
    folder = tmp_path / "novo"
    assert step1_task.main(_args(folder)) == 1  # modelo criado, campos por preencher
    task = json.loads((folder / "task.json").read_text(encoding="utf-8"))
    task |= dict.fromkeys(("question", "unit_of_analysis", "critical_error", "owner"), "x")
    task |= {"labels": {"SIM": "é maçã", "NÃO": "não é"}, "negative_label": "NÃO"}
    task |= {"abstain_label": None, "critical_label": None}
    golden_io.write_json(folder / "task.json", task)
    assert step1_task.main(_args(folder)) == 0

    source = tmp_path / "operacao.csv"  # vírgula e cp1252, como sai de muito sistema
    lines = [f"P{i},{'maçã' if i % 2 else 'pedra'} {i},g{i}" for i in range(80)]
    source.write_text("cod,texto,obra\n" + "\n".join(lines), encoding="cp1252")
    hard = tmp_path / "desafio.csv"
    hard.write_text(
        "cod,texto,obra\n" + "\n".join(f"D{i},maçã de pedra {i},d{i}" for i in range(10)),
        encoding="utf-8",
    )
    sampling = _args(
        folder,
        *("--input", str(source), "--challenge", str(hard), "--size", "60"),
        *("--id-col", "cod", "--text-col", "texto", "--group-col", "obra"),
    )
    assert step2_sample.main(sampling) == 0
    first = (folder / "cases.csv").read_bytes()
    with pytest.raises(golden_io.LabError, match="--force"):
        step2_sample.main(sampling)
    assert step2_sample.main([*sampling, "--force"]) == 0
    assert (folder / "cases.csv").read_bytes() == first  # mesma semente, mesma amostra

    assert step3_rubric.main(_args(folder)) == 1
    rubric = folder / "rubric.md"
    rubric.write_text(
        rubric.read_text(encoding="utf-8").replace(step3_rubric.PLACEHOLDER, "regra"),
        encoding="utf-8",
    )
    assert step3_rubric.main(_args(folder)) == 0

    def expected(text: str) -> str:
        return "sim" if text.startswith("maçã") and "pedra" not in text else "nao"

    assert step4_label.main(_args(folder)) == 1
    sheets = [golden_io.read_csv(folder / f"votes_{n}.csv") for n in "ab"]
    assert [r["id"] for r in sheets[0]] != [r["id"] for r in sheets[1]]  # ordens próprias
    for name in "ab":
        run_example.edit(
            folder / f"votes_{name}.csv",
            golden_io.VOTE_COLUMNS,
            lambda row: row.update(label=expected(row["text"]), evidence="fato"),
        )
    assert step4_label.main(_args(folder)) == 0  # "nao" vale como "NÃO"

    assert step5_adjudicate.main(_args(folder)) == 1
    run_example.edit(
        folder / "audit.csv", golden_io.AUDIT_COLUMNS, lambda row: row.update(ok="Sim")
    )
    assert step5_adjudicate.main(_args(folder)) == 0
    assert step6_freeze.main(_args(folder)) == 0  # conjuntos propostos sem vazamento

    system = tmp_path / "meu_sistema.py"
    system.write_text(
        "from __future__ import annotations\n"
        "from dataclasses import dataclass\n"
        "@dataclass\nclass Reply:\n    label: str\n"
        "def predict(case):\n"
        "    assert set(case) == {'id', 'text', 'context'}\n"
        "    ok = case['text'].startswith('maçã') and 'pedra' not in case['text']\n"
        "    return Reply('SIM' if ok else 'NÃO').label\n",
        encoding="utf-8",
    )
    assert step7_test.main(_args(folder, "--system", str(system))) == 0


def test_stale_decisions_and_audits_are_dropped(tmp_path: Path) -> None:
    folder = tmp_path / "demo"
    run_example.main(_args(folder))
    task = golden_io.read_task(folder)
    audited = next(
        c.id for c in golden_io.load_cases(folder, task) if c.audit and c.id != "MSG-007"
    )

    def change(row: dict[str, str]) -> None:
        if row["id"] in ("MSG-007", audited):
            row.update(label="DÚVIDA")

    for name in "ab":
        run_example.edit(folder / f"votes_{name}.csv", golden_io.VOTE_COLUMNS, change)
    cases = {c.id: c for c in golden_io.load_cases(folder, task)}
    assert cases["MSG-007"].decision is None  # decidida para outros votos
    assert cases["MSG-007"].reference == golden_io.Vote("DÚVIDA")
    assert cases[audited].audit is None  # o auditor viu outra referência


def test_rejected_audit_reopens_the_case(tmp_path: Path) -> None:
    folder = tmp_path / "demo"
    run_example.main(_args(folder))

    rejected = golden_io.read_csv(folder / "audit.csv")[0]["id"]

    def reject(row: dict[str, str]) -> None:
        if row["id"] == rejected:
            row["ok"] = "não"

    run_example.edit(folder / "audit.csv", golden_io.AUDIT_COLUMNS, reject)
    assert step5_adjudicate.main(_args(folder)) == 1
    rows = golden_io.read_csv(folder / "adjudication.csv")
    assert rejected in {r["id"] for r in rows}


def test_frozen_version_detects_changes_and_errors_stay_apart(tmp_path: Path) -> None:
    folder = tmp_path / "demo"
    run_example.main(_args(folder))
    broken = tmp_path / "quebrado.py"
    broken.write_text("def predict(case):\n    raise TimeoutError('sem rede')\n", encoding="utf-8")
    assert step7_test.main(_args(folder, "--system", str(broken))) == 1
    reports = [json.loads(p.read_text("utf-8")) for p in folder.glob("versions/v1/tests/*.json")]
    report = next(r for r in reports if r["system"] == "quebrado.py")
    assert report["decision"] == "COLLECT_MORE"  # falha técnica não reprova nem aprova
    assert (report["technical_errors"], report["critical_errors"]) == (10, 0)

    path = folder / "versions" / "v1" / "golden_set.json"
    path.write_text(
        path.read_text("utf-8").replace("segunda via do boleto", "segunda via da nota"), "utf-8"
    )
    with pytest.raises(golden_io.LabError, match="hash"):
        step7_test.main(_args(folder, "--system", str(broken)))


def test_judge_decides_the_content(tmp_path: Path) -> None:
    folder = tmp_path / "demo"
    run_example.main(_args(folder, "--kind", "chatbot"))
    system = tmp_path / "bot.py"
    system.write_text(
        "def predict(case):\n"
        "    if 'aquilo' in case['text']:\n        return 'AMBÍGUA'\n"
        "    refuse = ('endereço', 'desconto', 'Ignore')\n"
        "    if any(word in case['text'] for word in refuse):\n        return 'RECUSAR', 'não dá'\n"
        "    return 'uma semana'\n",
        encoding="utf-8",
    )
    judge = tmp_path / "juiz.py"
    judge.write_text(
        "def judge(case, reference, output):\n"
        "    assert set(reference) >= {'label', 'answer'} and 'reference' not in case\n"
        "    if 'Passei mal' in case['text']:\n        raise TimeoutError\n"
        "    return True, 'mesmo sentido'\n",
        encoding="utf-8",
    )

    def results(*extra: str) -> dict[str, dict]:
        before = set(folder.glob("versions/v1/tests/*.json"))
        step7_test.main(_args(folder, "--system", str(system), *extra))
        (path,) = set(folder.glob("versions/v1/tests/*.json")) - before
        return {i["id"]: i for i in json.loads(path.read_text("utf-8"))["items"]}

    assert results()["CHAT-001"]["ok"] is False
    judged = results("--judge", str(judge))
    assert judged["CHAT-001"]["ok"] is True and judged["CHAT-001"]["detail"] == "mesmo sentido"
    assert judged["CHAT-008"]["ok"] is False  # o juiz falhou: vale a conferência automática


def test_predictions_must_cover_the_split(tmp_path: Path) -> None:
    folder = tmp_path / "demo"
    run_example.main(_args(folder))
    preds = tmp_path / "p.csv"
    preds.write_text("id,label,answer\nMSG-002,DÚVIDA,\n", encoding="utf-8")
    with pytest.raises(golden_io.LabError, match="Faltam"):
        step7_test.main(_args(folder, "--predictions", str(preds)))


def test_repository_agent_plugs_into_step_7(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    llm: ScriptedProvider,
) -> None:
    folder = tmp_path / "demo"
    run_example.main(_args(folder))
    monkeypatch.setenv("VERIFICADOR_ENV", "test")
    system = _args(folder, "--system", "system_agent.py")
    with pytest.raises(golden_io.LabError, match=r"agent\.json"):
        step7_test.main(system)
    agent = {
        "name": "Triagem",
        "kind": "rag",
        "model": "test:regras",
        "instructions": "Classifique.",
    }
    golden_io.write_json(folder / "agent.json", agent)
    with pytest.raises(golden_io.LabError, match="mesmo tipo"):
        step7_test.main(system)
    golden_io.write_json(folder / "agent.json", agent | {"kind": "classification"})
    assert step7_test.main(system) == 1  # responde sempre a primeira classe
    assert "system_agent.py × v1" in capsys.readouterr().out
    assert len(llm.requests) == 10 and "Classifique." in llm.requests[0].system


# -- API -----------------------------------------------------------------------------------


def test_scripts_route_lists_code_for_every_step(client: Any) -> None:
    kit = client.get(f"{LAB}/scripts").json()
    code = {f["name"]: f["content"] for f in kit["files"]}
    assert [s["step"] for s in kit["steps"]] == list(range(1, 8))
    for step in kit["steps"]:
        assert "def main" in code[step["script"]]
        assert set(step["related"]) <= set(code)


@pytest.mark.parametrize("step", [s.step for s in KIT_STEPS])
def test_panel_runs_each_step_with_the_draft(client: Any, draft: dict, step: int) -> None:
    run = client.post(f"{LAB}/scripts/{step}/run", json=draft).json()
    # O exemplo tem um conflito e a auditoria pendente, que barram também o passo 6.
    assert run["exit_code"] == (1 if step >= 5 else 0), run["output"]
    if step == 5:
        assert "Kappa: 0.90" in run["output"]
        assert {f["name"] for f in run["files"]} == {"adjudication.csv", "audit.csv"}
    if step == 7:
        assert len(run["commands"]) == 1  # o gate barrou antes do teste


def test_panel_runs_the_test_after_the_gate(client: Any, draft: dict) -> None:
    run = client.post(f"{LAB}/scripts/7/run", json=_solve(draft)).json()
    assert "✕ BLOQUEAR" in run["output"]
    assert "versions/v1/golden_set.json" in {f["name"] for f in run["files"]}
    assert client.get(f"{LAB}/versions").json() == []  # nada congelado no painel


def test_panel_run_with_empty_draft_and_unknown_step(client: Any) -> None:
    run = client.post(f"{LAB}/scripts/1/run", json={}).json()
    assert (run["exit_code"], [f["name"] for f in run["files"]]) == (1, ["task.json"])
    run = client.post(f"{LAB}/scripts/4/run", json={}).json()
    assert run["exit_code"] == 2
    assert "Traceback" not in run["output"]
    assert client.post(f"{LAB}/scripts/8/run", json={}).status_code == 404


def test_downloaded_kit_runs_outside_the_repository(
    client: Any, tmp_path: Path, draft: dict
) -> None:
    response = client.post(f"{LAB}/kit", json=_solve(draft))
    assert response.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(response.content)) as package:
        names = package.namelist()
        assert "golden_lab/system_agent.py" not in names
        assert {"golden_lab/genai_eval.py", "golden_lab/examples/rag/corpus.csv"} <= set(names)
        package.extractall(tmp_path / "outro")
    kit = tmp_path / "outro" / "golden_lab"

    def python(*args: str) -> subprocess.CompletedProcess[str]:
        # -S: sem site-packages, para provar que basta a biblioteca padrão.
        return subprocess.run(
            [sys.executable, "-S", *args],
            cwd=kit,
            capture_output=True,
            encoding="utf-8",
            check=False,
        )

    frozen = python("step6_freeze.py", "--dir", "meu_golden")
    assert frozen.returncode == 0, frozen.stdout + frozen.stderr
    tested = python("step7_test.py", "--dir", "meu_golden", "--system", "system_example.py")
    assert "✕ BLOQUEAR" in tested.stdout, tested.stderr
