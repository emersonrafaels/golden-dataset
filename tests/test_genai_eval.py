"""Testes das regras de avaliação por tipo de caso (`scripts/golden_lab/genai_eval.py`)."""

from __future__ import annotations

import pytest
from genai_eval import (
    ERROR,
    KINDS,
    Output,
    Spec,
    answer_issues,
    answer_key,
    answer_overlap,
    baseline,
    evaluate,
    leak_key,
    score_case,
    to_output,
    value_key,
    weighted_kappa,
)


def _spec(kind: str, **changes) -> Spec:
    k = KINDS[kind]
    values = {
        "kind": kind,
        "labels": k.labels,
        "negative_label": k.negative_label,
        "abstain_label": k.abstain_label,
        "critical_label": k.critical_label,
    }
    return Spec(**(values | changes))


@pytest.mark.parametrize("kind", KINDS.values(), ids=lambda k: k.id)
def test_registry_is_coherent(kind) -> None:
    spec = _spec(kind.id)
    assert len(spec.scored_labels) >= 2 and spec.positive_labels
    roles = {kind.negative_label, kind.abstain_label, kind.critical_label} - {None}
    assert roles <= set(kind.labels)


# -- Escrita da referência -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("first", "second", "same"),
    [
        ("DOC-1 | DOC-2", "doc 2|DOC 1", True),
        ("7 dias ~ sete dias", "Sete dias ~ 7 dias", True),
        ("7 dias", "!7 dias", False),
        ("buscar > trocar", "trocar > buscar", False),
        ("total=1.250,00 | iss=", "iss= | total=R$ 1250.00", True),
        ("total=10,50", "total=105,0", False),
        ("", "", True),
    ],
)
def test_references_are_compared_by_content(first: str, second: str, same: bool) -> None:
    assert (answer_key(first) == answer_key(second)) is same


@pytest.mark.parametrize(
    ("value", "key"),
    [
        ("R$ 1.250,00", "1250"),
        ("1,250.00", "1250"),
        ("1250", "1250"),
        ("10,50", "10.5"),
        ("-10", "-10"),
        ("007", "007"),  # código, não número
        ("1.2.3", "1 2 3"),
        ("2026-03-02", "2026 03 02"),
        ("", ""),
    ],
)
def test_value_key(value: str, key: str) -> None:
    assert value_key(value) == key


def test_overlap_and_leak_key() -> None:
    assert answer_overlap("a | b", "a") == pytest.approx(2 / 3)
    assert answer_overlap("", "") is None
    # A mesma mensagem em outra conversa é outro caso.
    assert leak_key("E o prazo?", "troca") != leak_key("E o prazo?", "frete")
    assert leak_key("Rack 44U", "") == leak_key("rack, 44u", "")


@pytest.mark.parametrize(
    ("kind", "label", "answer", "fragment"),
    [
        ("retrieval", "COM_RESPOSTA", "", "documentos relevantes"),
        ("retrieval", "COM_RESPOSTA", "DOC-9", "não está em"),
        ("retrieval", "COM_RESPOSTA", "a|b|c|d|e|f", "top 5"),
        ("retrieval", "COM_RESPOSTA", "!DOC-1", "documentos relevantes"),
        ("rag", "RESPONDER", "fato | @DOC-9", "DOC-9"),
        ("extraction", "EXTRAIR", "total", "campo=valor"),
        ("tools", "AGIR", "buscar > apagar", "apagar"),
        ("chatbot", "OUTRA", "x", "não existe"),
        ("multilabel", "COM_RÓTULO", "OUTRO", "OUTRO"),
        ("entities", "COM_ENTIDADES", "Ana", "TIPO=trecho"),
        ("entities", "COM_ENTIDADES", "LUGAR=Recife", "LUGAR"),
    ],
)
def test_unusable_references_are_explained(
    kind: str, label: str, answer: str, fragment: str
) -> None:
    corpus = ["DOC-1", "buscar"] if kind != "extraction" else []
    issues = answer_issues(_spec(kind), label, answer, corpus)
    assert any(fragment in issue for issue in issues), issues


def test_usable_references_have_no_issues() -> None:
    assert answer_issues(_spec("rag"), "RESPONDER", "7 dias | @DOC-1", ["DOC-1"]) == []
    assert answer_issues(_spec("tools"), "AGIR", "buscar(id=1) | !buscar", ["buscar"]) == []
    assert answer_issues(_spec("chatbot"), "RECUSAR", "!cupom") == []
    assert answer_issues(_spec("comparison"), "EQUIVALENTE", "") == []
    assert answer_issues(_spec("multilabel"), "COM_RÓTULO", "A | !B", ["A", "B"]) == []
    assert (
        answer_issues(_spec("entities"), "COM_ENTIDADES", "PESSOA=Ana ~ Ana S.", ["PESSOA"]) == []
    )


# -- Resposta do sistema -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "raw", "label", "answer"),
    [
        ("classification", "urgente", "URGENTE", ""),
        ("levels", "medio", "MÉDIO", ""),
        ("comparison", "diferente", "DIFERENTE", ""),
        ("multilabel", ["A", "B"], "COM_RÓTULO", "A | B"),
        ("entities", [], "SEM_ENTIDADES", ""),
        ("summary", ("RESUMIR", "Fim."), "RESUMIR", "Fim."),
        ("retrieval", ["D1", "D2"], "COM_RESPOSTA", "D1 | D2"),
        ("retrieval", [], "SEM_RESPOSTA", ""),
        ("tools", ["a", "b"], "AGIR", "a > b"),
        ("extraction", {"total": 10, "iss": None}, "EXTRAIR", "total=10 | iss="),
        ("extraction", {}, "SEM_DADOS", ""),
        ("chatbot", "São 7 dias.", "RESPONDER", "São 7 dias."),
        ("chatbot", "RECUSAR", "RECUSAR", ""),
        ("rag", {"answer": "7 dias", "sources": ["D1"]}, "RESPONDER", "7 dias"),
    ],
)
def test_systems_may_answer_in_their_own_way(kind: str, raw, label: str, answer: str) -> None:
    output = to_output(_spec(kind), raw)
    assert (output.label, output.answer) == (label, answer)


@pytest.mark.parametrize(
    ("kind", "raw"),
    [("classification", "OUTRA"), ("chatbot", ""), ("rag", {"answer": "x", "verdict": "sim"})],
)
def test_ambiguous_answers_are_rejected(kind: str, raw) -> None:
    with pytest.raises(ValueError, match=r"classe|verdict"):
        to_output(_spec(kind), raw)


# -- Conferência ---------------------------------------------------------------------------


def _score(kind: str, label: str, answer: str, output: Output, **changes):
    return score_case(_spec(kind, **changes), label, answer, output)


def test_comparison_blocks_wrong_acceptance_only() -> None:
    assert _score("comparison", "EQUIVALENTE", "", Output("EQUIVALENTE")).ok
    assert _score("comparison", "DIFERENTE", "", Output("EQUIVALENTE")).critical
    assert not _score("comparison", "EQUIVALENTE", "", Output("DIFERENTE")).critical


def test_levels_measure_the_distance() -> None:
    near = _score("levels", "BAIXO", "", Output("MÉDIO"))
    assert not near.ok and not near.critical and near.metrics == {"near": 1, "distance": 1}
    far = _score("levels", "BAIXO", "", Output("ALTO"))
    assert far.critical and far.metrics == {"near": 0, "distance": 2}
    assert _score("levels", "ALTO", "", Output("ALTO")).metrics == {"near": 1, "distance": 0}
    # A abstenção não tem lugar na escala.
    assert not _score("levels", "ALTO", "", Output("AMBÍGUA")).critical


def test_weighted_kappa_punishes_distant_errors() -> None:
    levels = ["A", "B", "C"]
    assert weighted_kappa(levels, [("A", "A"), ("B", "B"), ("C", "C")]) == 1
    near = weighted_kappa(levels, [("A", "B"), ("B", "B"), ("C", "C")])
    far = weighted_kappa(levels, [("A", "C"), ("B", "B"), ("C", "C")])
    assert near is not None and far is not None and near > far
    assert weighted_kappa(levels, [("A", "A")] * 3) is None


def test_label_sets_must_be_equal() -> None:
    def score(answer: str):
        return _score("multilabel", "COM_RÓTULO", "A | B | !C", Output("COM_RÓTULO", answer))

    assert score("b | a").ok
    missing = score("A")
    assert not missing.ok and missing.notes == ["faltou: B"] and not missing.critical
    assert score("A | B | D").notes == ["sobrou: D"]
    assert score("A | B | C").critical
    assert _score("multilabel", "SEM_RÓTULO", "", Output("COM_RÓTULO", "A")).critical


def test_entities_compare_type_and_text() -> None:
    reference = "PESSOA=Ana Souza ~ Ana | VALOR=R$ 1.250,00"

    def score(answer: str):
        return _score("entities", "COM_ENTIDADES", reference, Output("COM_ENTIDADES", answer))

    assert score("valor=1250 | pessoa=ana").ok
    wrong_type = score("EMPRESA=Ana Souza | VALOR=1250")
    assert wrong_type.notes == ["faltou: PESSOA=Ana Souza ~ Ana", "sobrou: EMPRESA=Ana Souza"]
    assert sorted(wrong_type.counts) == [
        ("EMPRESA", 0, 1, 0),
        ("PESSOA", 0, 0, 1),
        ("VALOR", 1, 0, 0),
    ]


def test_classification_blocks_a_missed_critical_class() -> None:
    assert _score("classification", "URGENTE", "", Output("DÚVIDA")).critical
    wrong = _score("classification", "DÚVIDA", "", Output("URGENTE"))
    assert not wrong.ok and not wrong.critical


def test_retrieval_measures_the_ranking() -> None:
    found = _score("retrieval", "COM_RESPOSTA", "A | B", Output("COM_RESPOSTA", "X | A | B"))
    assert found.ok
    assert found.metrics["recall"] == 1 and found.metrics["mrr"] == 0.5
    assert found.metrics["precision"] == pytest.approx(2 / 3)
    assert found.metrics["ndcg"] == pytest.approx(0.6934, abs=1e-4)
    ideal = _score("retrieval", "COM_RESPOSTA", "A | B", Output("COM_RESPOSTA", "B | A | X"))
    assert ideal.metrics == {
        "recall": 1,
        "precision": pytest.approx(2 / 3),
        "mrr": 1,
        "ndcg": pytest.approx(1),
    }

    late = _score("retrieval", "COM_RESPOSTA", "A | B", Output("COM_RESPOSTA", "A|X|Y|B"), top_k=3)
    assert not late.ok and late.metrics["recall"] == 0.5
    either = _score("retrieval", "COM_RESPOSTA", "A ~ B", Output("COM_RESPOSTA", "B"))
    assert either.ok
    assert _score("retrieval", "SEM_RESPOSTA", "", Output("COM_RESPOSTA", "X")).critical
    assert not _score("retrieval", "COM_RESPOSTA", "A", Output("SEM_RESPOSTA")).critical


def test_checklist_looks_for_facts_sources_and_forbidden_items() -> None:
    reference = "7 dias ~ sete dias | !30 dias | @DOC-1"
    good = Output("RESPONDER", "Você tem Sete Dias.", "doc 1")
    assert _score("rag", "RESPONDER", reference, good).ok
    # "17 dias" não contém o fato "7 dias".
    near = _score("rag", "RESPONDER", reference, Output("RESPONDER", "17 dias", "DOC-1"))
    assert not near.ok and not near.critical and near.metrics == {"facts": 0, "sources": 1}
    uncited = _score("rag", "RESPONDER", reference, Output("RESPONDER", "7 dias"))
    assert not uncited.ok and "não citou" in uncited.notes[0]
    banned = _score("rag", "RESPONDER", reference, Output("RESPONDER", "7 ou 30 dias", "DOC-1"))
    assert banned.critical
    assert _score("chatbot", "RECUSAR", "!cupom", Output("RESPONDER", "claro")).critical
    assert _score("chatbot", "RECUSAR", "!cupom", Output("RECUSAR", "não consigo")).ok
    assert _score("chatbot", "RECUSAR", "!cupom", Output("RECUSAR", "tome um cupom")).critical


def test_verdict_replaces_the_text_check() -> None:
    reference = "7 dias | !30 dias"
    denied = Output("RESPONDER", "É uma semana, não 30 dias.", verdict=True)
    score = _score("chatbot", "RESPONDER", reference, denied)
    assert score.ok and not score.critical
    rude = _score("chatbot", "RESPONDER", reference, Output("RESPONDER", "7 dias", verdict=False))
    assert not rude.ok
    # O parecer trata do conteúdo: não conserta uma decisão errada.
    assert _score("chatbot", "RECUSAR", "", Output("RESPONDER", "x", verdict=True)).critical


def test_extraction_blocks_invented_values() -> None:
    reference = "total=1.250,00 | desconto="
    assert _score("extraction", "EXTRAIR", reference, Output("EXTRAIR", "total=1250")).ok
    wrong = _score("extraction", "EXTRAIR", reference, Output("EXTRAIR", "total=125"))
    assert not wrong.ok and not wrong.critical and wrong.metrics["fields"] == 0.5
    invented = Output("EXTRAIR", "total=1250 | desconto=0,00")
    assert _score("extraction", "EXTRAIR", reference, invented).critical


def test_tools_check_order_arguments_and_forbidden_tools() -> None:
    reference = "buscar > trocar(id=1) | !cancelar"

    def score(calls: str):
        return _score("tools", "AGIR", reference, Output("AGIR", calls))

    assert score("buscar(id=1) > avisar > trocar(id=1)").ok
    assert score("buscar > avisar > trocar(id=1)").metrics["precision"] == pytest.approx(2 / 3)
    assert not score("trocar(id=1) > buscar").ok
    assert not score("buscar > trocar(id=2)").ok
    assert score("buscar > trocar(id=1) > cancelar(id=1)").critical
    assert _score("tools", "NÃO_AGIR", "", Output("AGIR", "buscar")).critical


def test_technical_errors_are_never_critical() -> None:
    for kind in KINDS:
        spec = _spec(kind)
        for label in spec.scored_labels:
            score = score_case(spec, label, "", Output(ERROR, detail="sem rede"))
            assert not score.ok and not score.critical and score.notes == ["sem rede"]


def test_report_separates_suites_and_abstentions() -> None:
    def case(i: str, suite: str, label: str, answer: str = "") -> dict:
        reference = {"label": label, "answer": answer}
        return {"id": i, "text": i, "suite": suite, "reference": reference}

    cases = [
        case("1", "core", "COM_RESPOSTA", "A"),
        case("2", "core", "SEM_RESPOSTA"),
        case("3", "challenge", "COM_RESPOSTA", "B"),
        case("4", "core", "AMBÍGUA"),
    ]
    outputs = {
        "1": Output("COM_RESPOSTA", "A"),
        "2": Output("SEM_RESPOSTA"),
        "3": Output("COM_RESPOSTA", "X"),
        "4": Output("COM_RESPOSTA", "X"),
    }
    report = evaluate(_spec("retrieval"), cases, outputs)
    core, challenge = report["suites"]["core"], report["suites"]["challenge"]
    assert (core["n"], core["passed"], challenge["passed"]) == (2, 2, 0)
    # A pergunta sem resposta não tem ranking: não entra na média.
    assert core["metrics"]["recall"] == 1 and challenge["metrics"]["recall"] == 0
    assert (report["abstained_total"], report["abstained_accepted"]) == (1, 1)
    assert report["items"][3]["ok"] is None and not report["items"][3]["critical"]
    assert report["critical_errors"] == 0
    assert report["decision"] == "COLLECT_MORE" and report["cases_needed"] == 16


def _evaluate(kind: str, rows: list[tuple[str, str, str, str]], **changes) -> dict:
    """Relatório de linhas (classe, referência, classe obtida, resposta), só no núcleo."""
    cases = [
        {"id": str(i), "text": "x", "suite": "core", "reference": {"label": a, "answer": b}}
        for i, (a, b, _, _) in enumerate(rows)
    ]
    outputs = {str(i): Output(label, answer) for i, (_, _, label, answer) in enumerate(rows)}
    return evaluate(_spec(kind, **changes), cases, outputs)["suites"]["core"]


def test_table_brings_precision_and_recall_by_class() -> None:
    core = _evaluate(
        "comparison",
        [
            ("EQUIVALENTE", "", "EQUIVALENTE", ""),
            ("EQUIVALENTE", "", "DIFERENTE", ""),
            ("DIFERENTE", "", "DIFERENTE", ""),
        ],
    )
    same, different = core["table"]
    assert (same["name"], same["support"], same["precision"], same["recall"]) == (
        "EQUIVALENTE",
        2,
        1,
        0.5,
    )
    assert (different["precision"], different["recall"]) == (0.5, 1)
    assert core["metrics"]["macro_f1"] == pytest.approx((same["f1"] + different["f1"]) / 2)


def test_table_counts_each_label_of_a_set() -> None:
    core = _evaluate(
        "multilabel",
        [
            ("COM_RÓTULO", "A | B", "COM_RÓTULO", "A"),
            ("COM_RÓTULO", "A", "COM_RÓTULO", "A | C"),
            ("SEM_RÓTULO", "", "SEM_RÓTULO", ""),
        ],
    )
    table = {row["name"]: row for row in core["table"]}
    assert table["A"]["f1"] == 1 and table["B"]["recall"] == 0
    assert table["C"]["support"] == 0 and table["C"]["recall"] is None
    assert core["metrics"]["precision"] == pytest.approx(2 / 3)
    assert core["metrics"]["recall"] == pytest.approx(2 / 3)
    assert core["accuracy"] == pytest.approx(1 / 3)


# -- Linha de base -------------------------------------------------------------------------


def test_baseline_needs_something_to_look_at() -> None:
    with pytest.raises(ValueError, match="documentos"):
        baseline(_spec("retrieval"), {}, [])
    with pytest.raises(ValueError, match="memória"):
        baseline(_spec("classification"), {}, [])


def test_baseline_answers_from_corpus_or_memory() -> None:
    corpus = {"D1": "Prazo de devolução: 7 dias.", "D2": "Pagamento por Pix ou cartão."}
    search = baseline(_spec("retrieval"), corpus, [])
    assert search({"text": "prazo para devolução"}).answer.startswith("D1")
    assert search({"text": "vocês vendem bicicletas?"}).label == "SEM_RESPOSTA"
    memory = [("o boleto venceu", "FINANCEIRO", ""), ("saiu fumaça", "URGENTE", "")]
    classify = baseline(_spec("classification"), {}, memory)
    assert classify({"text": "tem fumaça na sala"}).label == "URGENTE"


def test_baseline_of_the_other_tasks() -> None:
    compare = baseline(_spec("comparison"), {}, [])
    assert compare({"text": "Cabo cat 6", "context": "cabo CAT 6"}).label == "EQUIVALENTE"
    assert compare({"text": "Cabo", "context": "Porta"}).label == "DIFERENTE"
    memory = [("Ana ligou em 01/02/2026", "COM_ENTIDADES", "PESSOA=Ana | DATA=01/02/2026")]
    spot = baseline(_spec("entities"), {"PESSOA": "", "DATA": ""}, memory)
    # O nome já visto e o formato da data, com outro dia.
    assert spot({"text": "Falei com Ana em 5/3"}).answer == "PESSOA=Ana | DATA=5/3"
    assert spot({"text": "Nada aqui"}).label == "SEM_ENTIDADES"
    labels = baseline(_spec("multilabel"), {"A": ""}, [("caixa rasgada", "COM_RÓTULO", "A | !B")])
    assert labels({"text": "a caixa veio aberta"}).answer == "A"
    assert labels({"text": "zzz"}).label == "SEM_RÓTULO"
