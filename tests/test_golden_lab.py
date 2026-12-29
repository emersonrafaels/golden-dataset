"""Testes do Golden Lab: auditoria do rascunho, congelamento e teste contra a versão."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tests.fakes import ScriptedProvider, solve
from verificador.golden.genai import ERROR, KINDS, Output, cases_needed, wilson_interval
from verificador.golden.lab import (
    LabCase,
    LabDraft,
    LabSplit,
    LabVote,
    audit_sample,
    cohen_kappa,
)
from verificador.golden.lab_store import LabDecision, LabTester, LabVersion

LAB = "/api/golden-lab"
CORE_DOUBTS = ("MSG-002", "MSG-003", "MSG-005", "MSG-006")


def _solve(client: Any, draft: dict) -> dict:
    """Resolve as pendências que o exemplo traz de propósito."""
    return solve(draft, client.post(f"{LAB}/audit", json=draft).json()["audit_sample"])


@pytest.fixture
def ready(client: Any) -> dict:
    return _solve(client, client.get(f"{LAB}/example").json())


def _failed(client: Any, draft: dict) -> set[str]:
    audit = client.post(f"{LAB}/audit", json=draft).json()
    assert audit["ready"] is all(c["ok"] for c in audit["controls"])
    return {c["id"] for c in audit["controls"] if not c["ok"]}


# -- Estatística -------------------------------------------------------------------------


def test_kappa_matches_the_official_material_examples() -> None:
    # Metade SIM, metade NÃO: Pe = 0,5 (exemplo do glossário do material).
    pairs = [("S", "S")] * 45 + [("N", "N")] * 45 + [("S", "N")] * 5 + [("N", "S")] * 5
    agreement = cohen_kappa(pairs)
    assert agreement.observed == pytest.approx(0.9)
    assert agreement.expected == pytest.approx(0.5)
    assert agreement.kappa == pytest.approx(0.8)


def test_kappa_is_undefined_without_items_or_variation() -> None:
    assert cohen_kappa([]).kappa is None
    assert cohen_kappa([("S", "S")] * 5).kappa is None


def test_wilson_interval_and_cases_needed() -> None:
    low, high = wilson_interval(95, 100)
    assert (low, high) == (pytest.approx(0.8882, abs=1e-4), pytest.approx(0.9785, abs=1e-4))
    n = cases_needed(1.0, 0.8)
    assert n == 16
    assert wilson_interval(16, 16)[0] >= 0.8 > wilson_interval(15, 15)[0]
    assert cases_needed(0.8, 0.8) is None


# -- Rascunho e auditoria ----------------------------------------------------------------


def test_votes_disagree_on_class_or_content() -> None:
    vote = LabVote(label="COM_ENTIDADES", answer="PESSOA=Ana Souza")
    same = LabVote(label="COM_ENTIDADES", answer="pessoa=ANA SOUZA ")
    other = LabVote(label="COM_ENTIDADES", answer="PESSOA=Rui Melo")
    assert LabCase(id="1", votes=(vote, same)).reference == vote
    assert LabCase(id="1", votes=(vote, other)).in_conflict
    assert LabCase(id="1", votes=(vote, None)).reference is None
    # A ordem dos itens não é conflito; a das ferramentas (>) é.
    docs = [
        LabVote(label="X", answer=a) for a in ("DOC-1 | DOC-2", "doc 2|DOC-1", "A > B", "B > A")
    ]
    assert docs[0].same_as(docs[1])
    assert not docs[2].same_as(docs[3])


def test_audit_sample_does_not_depend_on_case_order() -> None:
    cases = [LabCase(id=f"C-{i}") for i in range(30)]
    assert audit_sample(cases) == audit_sample(reversed(cases))
    assert len(audit_sample(cases)) == 6
    assert len(audit_sample(cases[:4])) == 3


def test_empty_draft_is_audited_without_errors(client: Any) -> None:
    assert _failed(client, {}) == {
        "completeness",
        "coverage",
        "leakage",
        "agreement",
        "audit",
        "pending",
    }


@pytest.mark.parametrize("kind", KINDS)
def test_example_ships_with_problems_to_solve(client: Any, kind: str) -> None:
    draft = client.get(f"{LAB}/example", params={"kind": kind}).json()
    leak = {"leakage"} if kind == "comparison" else set()  # só este traz um vazamento
    assert _failed(client, draft) == {"audit", "pending"} | leak
    assert all(c["synthetic"] for c in draft["cases"])
    assert _failed(client, _solve(client, draft)) == set()


def test_each_control_blocks_its_own_problem(client: Any, ready: dict) -> None:
    def variant(change) -> set[str]:
        draft = json.loads(json.dumps(ready))
        change(draft, {c["id"]: c for c in draft["cases"]})
        return _failed(client, draft)

    assert variant(lambda d, c: d["task"].update(rubric="  ")) == {"completeness"}
    assert variant(lambda d, c: c["MSG-002"].update(evidence="")) == {"completeness"}

    def unknown_class(d: dict, c: dict) -> None:
        c["MSG-003"]["votes"] = [{"label": "OUTRA"}, {"label": "OUTRA"}]

    assert "completeness" in variant(unknown_class)

    def split_group(d: dict, c: dict) -> None:
        c["MSG-004"]["split"] = "dev"  # o grupo dela continua no holdout

    assert variant(split_group) == {"leakage"}

    def reject(d: dict, c: dict) -> None:
        next(x for x in d["cases"] if x["audit"])["audit"] = False

    assert variant(reject) == {"audit"}

    def no_challenge(d: dict, c: dict) -> None:
        for case in d["cases"]:
            case["suite"] = "core"

    assert variant(no_challenge) == {"coverage"}


def test_repeated_description_across_splits_is_leakage(client: Any, ready: dict) -> None:
    source = next(c for c in ready["cases"] if c["split"] == "holdout")
    clone = {**source, "item_id": "CLONE", "group_id": "Outro grupo", "split": "dev"}
    ready["cases"].append({**clone, "text": source["text"].upper()})
    assert "leakage" in _failed(client, ready)


# -- Congelamento ------------------------------------------------------------------------


def test_freeze_is_blocked_until_the_gate_passes(client: Any, tmp_path: Path) -> None:
    draft = client.get(f"{LAB}/example", params={"kind": "comparison"}).json()
    response = client.post(f"{LAB}/versions", json=draft)
    assert response.status_code == 422
    assert "Vazamento entre conjuntos" in response.json()["detail"]
    assert client.get(f"{LAB}/versions").json() == []
    assert not (tmp_path / "lab").exists()


def test_freeze_writes_a_new_immutable_version(client: Any, ready: dict, tmp_path: Path) -> None:
    first = client.post(f"{LAB}/versions", json=ready).json()
    second = client.post(f"{LAB}/versions", json=ready).json()
    assert (first["version"], second["version"]) == ("v1", "v2")
    assert first["sha256"] == second["sha256"]  # mesmo conteúdo, mesmo hash
    assert [v["version"] for v in client.get(f"{LAB}/versions").json()] == ["v2", "v1"]

    folder = tmp_path / "lab" / "v1"
    assert {p.name for p in folder.iterdir()} == {"golden_set.json", "labels.csv", "ficha.md"}
    card = (folder / "ficha.md").read_text(encoding="utf-8")
    assert first["sha256"] in card and "votos do exemplo didático" in card
    labels = (folder / "labels.csv").read_text(encoding="utf-8-sig").splitlines()
    assert labels[0] == "id;text;context;suite;split;label;answer"
    assert len(labels) == 1 + len(ready["cases"])


def test_order_of_the_scale_is_part_of_the_version(client: Any) -> None:
    draft = _solve(client, client.get(f"{LAB}/example", params={"kind": "levels"}).json())
    first = client.post(f"{LAB}/versions", json=draft).json()
    draft["task"]["labels"] = dict(reversed(draft["task"]["labels"].items()))
    second = client.post(f"{LAB}/versions", json=draft).json()
    assert first["sha256"] != second["sha256"]
    # A ordem sobrevive à gravação: ela é a escala.
    stored = client.get(f"{LAB}/versions/v1").json()["task"]["labels"]
    assert list(stored)[:4] == ["BAIXO", "MÉDIO", "ALTO", "CRÍTICO"]


def test_tampered_version_is_rejected(client: Any, ready: dict, tmp_path: Path) -> None:
    client.post(f"{LAB}/versions", json=ready)
    path = tmp_path / "lab" / "v1" / "golden_set.json"
    path.write_text(
        path.read_text(encoding="utf-8").replace("Cobrança repetida", "Cobrança única"),
        encoding="utf-8",
    )
    response = client.get(f"{LAB}/versions/v1")
    assert response.status_code == 422 and "hash" in response.json()["detail"]
    assert client.post(f"{LAB}/versions/v1/baseline", json={}).status_code == 422
    assert client.get(f"{LAB}/versions").json()[0]["error"]


@pytest.mark.parametrize("name", ["v9", "v0", "..", "lab_example", "v1%2F.."])
def test_unknown_version_is_404(client: Any, name: str) -> None:
    assert client.get(f"{LAB}/versions/{name}").status_code == 404


# -- Teste contra a versão ---------------------------------------------------------------


def test_baseline_never_calls_the_model(client: Any, ready: dict, llm: ScriptedProvider) -> None:
    client.post(f"{LAB}/versions", json=ready)
    report = client.post(f"{LAB}/versions/v1/baseline", json={"split": "holdout"}).json()
    assert report["method"] == "baseline" and report["technical_errors"] == 0
    assert {r["id"] for r in report["items"]} == {
        c["id"] for c in ready["cases"] if c["split"] == "holdout"
    }
    stored = client.get(f"{LAB}/versions/v1").json()
    assert stored["tests"] == [report] and llm.requests == []


def test_memory_cannot_be_tested(client: Any, ready: dict) -> None:
    client.post(f"{LAB}/versions", json=ready)
    response = client.post(f"{LAB}/versions/v1/baseline", json={"split": "memory"})
    assert response.status_code == 422


def test_development_informs_but_does_not_decide(client: Any, ready: dict) -> None:
    client.post(f"{LAB}/versions", json=ready)
    report = client.post(f"{LAB}/versions/v1/baseline", json={"split": "dev"}).json()
    assert report["decision"] is None and report["reasons"]


def _frozen(client: Any, draft: dict) -> LabVersion:
    body = client.post(f"{LAB}/versions", json=draft).json()
    return LabVersion.model_validate(body)


def _perfect(frozen: LabVersion) -> dict[str, Output]:
    """Respostas iguais à referência."""
    references = {c.id: c.reference for c in LabTester.cases_of(frozen, LabSplit.HOLDOUT)}
    return {i: Output(vote.label, vote.answer or "") for i, vote in references.items()}


def _report(frozen: LabVersion, outputs: dict[str, Output]):
    return LabTester().report(
        frozen, LabSplit.HOLDOUT, outputs, test_id="t", method="baseline", system="teste"
    )


def test_decision_approves_blocks_or_asks_for_more(client: Any, ready: dict) -> None:
    ready["task"].update(min_accuracy=0.8, max_critical_errors=0)
    frozen = _frozen(client, ready)
    perfect = _perfect(frozen)

    # 100% de acerto em poucos casos ainda não garante 80%.
    few = _report(frozen, perfect)
    assert few.decision is LabDecision.COLLECT_MORE and few.cases_needed == 16

    ready["task"]["min_accuracy"] = 0.5
    relaxed = _frozen(client, ready)
    assert _report(relaxed, perfect).decision is LabDecision.APPROVED

    # Erro impeditivo na suíte de desafio bloqueia mesmo com o núcleo perfeito.
    wrong = {**perfect, "MSG-007": Output("FINANCEIRO")}
    blocked = _report(relaxed, wrong)
    assert blocked.decision is LabDecision.BLOCKED and blocked.critical_errors == 1

    # Erros que não são impeditivos bloqueiam pelo acerto do núcleo.
    missed = _report(relaxed, {**perfect, **dict.fromkeys(CORE_DOUBTS, Output("URGENTE"))})
    assert missed.decision is LabDecision.BLOCKED and missed.critical_errors == 0
    failing = _report(relaxed, dict.fromkeys(perfect, Output(ERROR)))
    assert failing.decision is LabDecision.COLLECT_MORE


def test_report_requires_every_case_of_the_split(client: Any, ready: dict) -> None:
    frozen = _frozen(client, ready)
    outputs = _perfect(frozen)
    outputs.popitem()
    with pytest.raises(ValueError, match="não corresponde"):
        _report(frozen, outputs)


# -- Todos os tipos de caso ------------------------------------------------------------------


@pytest.fixture(params=KINDS)
def solved(request: pytest.FixtureRequest, client: Any) -> dict:
    """Exemplo resolvido de cada tipo."""
    draft = client.get(f"{LAB}/example", params={"kind": request.param}).json()
    return _solve(client, draft)


def _answers(frozen: LabVersion) -> str:
    """CSV de um sistema que acerta tudo."""
    lines = ["id;label;answer;sources"]
    for case in LabTester.cases_of(frozen, LabSplit.HOLDOUT):
        items = [i.strip() for i in (case.reference.answer or "").split("|")]
        # A primeira forma de cada fato exigido; as fontes vão na coluna própria.
        said = [i.split("~")[0].strip() for i in items if i and i[0] not in "!@"]
        cited = [i[1:].strip() for i in items if i.startswith("@")]
        lines.append(";".join([case.id, case.reference.label, "|".join(said), "|".join(cited)]))
    return "\n".join(lines)


def test_every_kind_is_frozen_and_tested(client: Any, solved: dict, tmp_path: Path) -> None:
    kind = solved["task"]["kind"]
    frozen = _frozen(client, solved)
    card = (tmp_path / "lab" / "v1" / "ficha.md").read_text(encoding="utf-8")
    assert KINDS[kind].name in card
    assert client.get(f"{LAB}/versions").json()[0]["kind"] == kind

    baseline = client.post(f"{LAB}/versions/v1/baseline", json={}).json()
    assert baseline["technical_errors"] == 0
    assert baseline["suites"]["core"]["n"] >= 5
    assert set(baseline["suites"]["core"]["metrics"]) <= set(KINDS[kind].metrics)

    body = {"system": "meu sistema", "csv_text": _answers(frozen)}
    perfect = client.post(f"{LAB}/versions/v1/answers", json=body).json()
    assert [i["notes"] for i in perfect["items"] if i["ok"] is False] == []
    assert (perfect["method"], perfect["critical_errors"]) == ("upload", 0)
    assert perfect["decision"] == "COLLECT_MORE"  # tudo certo, mas poucos casos
    # A precisão da busca depende do top k, e a distância dos níveis é zero quando acerta.
    ideal = {"distance": 0}
    for suite in perfect["suites"].values():
        assert all(v == ideal.get(name, 1) for name, v in suite["metrics"].items())
        assert all(row["recall"] in (1, None) for row in suite["table"])
    assert len(client.get(f"{LAB}/versions/v1").json()["tests"]) == 2

    summary = client.get(f"{LAB}/tests").json()
    assert [t["method"] for t in summary] == ["upload", "baseline"]
    assert summary[0]["kind"] == kind and "items" not in summary[0]


def test_inputs_never_carry_the_reference(client: Any) -> None:
    draft = client.get(f"{LAB}/example", params={"kind": "rag"}).json()
    client.post(f"{LAB}/versions", json=_solve(client, draft))
    response = client.get(f"{LAB}/versions/v1/inputs")
    assert "attachment" in response.headers["content-disposition"]
    header, *rows = response.content.decode("utf-8-sig").splitlines()
    assert header == "id;text;context;label;answer;sources;verdict"
    assert rows and all(row.endswith(";;;;") for row in rows)
    assert "DOC-" not in "".join(rows)
    assert client.get(f"{LAB}/versions/v1/inputs?split=memory").status_code == 422


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda t: t.replace("id;", "codigo;", 1), "coluna id"),
        (lambda t: t.rsplit("\n", 1)[0], "faltam"),
        (lambda t: t + "\nX;RECUSAR;;", "sobram"),
        (lambda t: t + "\n" + t.splitlines()[1], "repetidos"),
        (lambda t: t.replace("RECUSAR", "TALVEZ", 1), "não existe na tarefa"),
    ],
)
def test_bad_answers_are_explained(client: Any, change, message: str) -> None:
    draft = client.get(f"{LAB}/example", params={"kind": "rag"}).json()
    frozen = _frozen(client, _solve(client, draft))
    body = {"system": "s", "csv_text": change(_answers(frozen))}
    response = client.post(f"{LAB}/versions/v1/answers", json=body)
    assert response.status_code == 422 and message in response.json()["detail"]
    assert client.get(f"{LAB}/versions/v1").json()["tests"] == []


def test_comparison_needs_the_second_text(client: Any) -> None:
    draft = client.get(f"{LAB}/example", params={"kind": "comparison"}).json()
    draft["cases"][0]["context"] = None
    issues = client.post(f"{LAB}/audit", json=draft).json()["issues"]
    assert ("CMP-001", "Falta “Texto B”.") in [(i["case_id"], i["message"]) for i in issues]


def test_reference_must_be_answerable(client: Any) -> None:
    draft = client.get(f"{LAB}/example", params={"kind": "retrieval"}).json()
    vote = {"label": "COM_RESPOSTA", "answer": "DOC-99"}
    draft["cases"][0]["votes"] = [vote, {**vote, "answer": None}]
    draft["cases"][1]["votes"] = [{"label": "OUTRA"}, None]
    messages = [i["message"] for i in client.post(f"{LAB}/audit", json=draft).json()["issues"]]
    assert any("DOC-99" in m and "documentos" in m for m in messages)
    assert any("Preencha" in m for m in messages)
    assert any("OUTRA" in m for m in messages)


def test_unknown_kind_or_role_is_rejected(client: Any) -> None:
    assert client.get(f"{LAB}/example?kind=nada").status_code == 404
    assert client.post(f"{LAB}/audit", json={"task": {"kind": "nada"}}).status_code == 422
    task = {"kind": "chatbot", "labels": {"SIM": "", "NÃO": ""}, "negative_label": "OUTRA"}
    assert client.post(f"{LAB}/audit", json={"task": task}).status_code == 422
    assert {k["id"] for k in client.get(f"{LAB}/kinds").json()} == set(KINDS)


def test_draft_round_trips_through_json(client: Any, ready: dict) -> None:
    draft = LabDraft.model_validate(ready)
    assert LabDraft.model_validate_json(draft.model_dump_json()) == draft


def test_official_material_is_served(client: Any) -> None:
    response = client.get("/golden-lab")
    assert response.status_code == 200
    assert "<title>Golden Lab</title>" in response.text
    # Telas para onde os passos do lab do painel apontam.
    for slug in ("decisoes", "amostra", "rubricas", "curadoria", "kappa", "gate-dados", "gate"):
        assert f'data-slug="{slug}"' in response.text
