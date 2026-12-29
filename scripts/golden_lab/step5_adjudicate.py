"""Passo 5: adjudique e valide.

Mede a concordância entre os revisores (Kappa de Cohen na classe e, quando a referência tem
itens, a coincidência entre eles), lista os conflitos em
`adjudication.csv` e sorteia a amostra da auditoria em `audit.csv`.

    python step5_adjudicate.py --dir meu_golden

Preencha `label`, `answer` e `reason` em `adjudication.csv`. Rode de novo e peça a quem
não rotulou que marque `ok` com sim ou não em `audit.csv`.
"""

from __future__ import annotations

import hashlib
import math
from collections import Counter
from collections.abc import Iterable, Sequence
from pathlib import Path

from genai_eval import KINDS, answer_overlap, percent
from golden_io import (
    AUDIT_COLUMNS,
    DECISION_COLUMNS,
    Case,
    finish,
    load_cases,
    make_parser,
    read_task,
    run,
    write_csv,
)
from step4_label import check_votes, missing_votes

MIN_KAPPA = 0.80
MIN_AUDIT_APPROVAL = 0.95
AUDIT_FRACTION = 0.20
MIN_AUDIT_SAMPLE = 3


def cohen_kappa(pairs: Sequence[tuple[str, str]]) -> tuple[float, float, float | None] | None:
    """Acordo observado, acordo esperado e Kappa de Cohen entre dois revisores.

    Args:
        pairs: Classe do revisor A e classe do revisor B, por caso.

    Returns:
        (observado, esperado, kappa), ou None sem pares. O Kappa é None quando uma única
        classe domina os dois revisores.
    """
    n = len(pairs)
    if not n:
        return None
    observed = sum(a == b for a, b in pairs) / n
    first, second = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    expected = sum(first[label] * second[label] for label in first) / n**2
    if math.isclose(expected, 1.0):
        return observed, expected, None
    return observed, expected, (observed - expected) / (1 - expected)


def label_pairs(cases: Iterable[Case]) -> list[tuple[str, str]]:
    """Classes dos dois revisores, nos casos em que ambos votaram."""
    return [(a.label, b.label) for a, b in (c.votes for c in cases) if a and b]


def item_agreement(cases: Iterable[Case]) -> float | None:
    """Coincidência média (F1) dos itens, nos casos em que os dois deram a mesma classe.

    Só informa: os itens que não coincidem viram conflitos a decidir.
    """
    found = [
        overlap
        for a, b in (c.votes for c in cases)
        if a
        and b
        and a.label == b.label
        and (overlap := answer_overlap(a.answer, b.answer)) is not None
    ]
    return sum(found) / len(found) if found else None


def audit_sample(ids: Iterable[str]) -> list[str]:
    """Sorteia os casos da auditoria pelo hash do ID.

    Quem monta a base não escolhe o que será auditado, e o mesmo conjunto dá sempre a
    mesma amostra.
    """
    ordered = sorted(set(ids), key=lambda i: hashlib.sha256(i.encode("utf-8")).hexdigest())
    size = max(MIN_AUDIT_SAMPLE, math.ceil(len(ordered) * AUDIT_FRACTION))
    return sorted(ordered[:size])


def write_decisions(path: Path, cases: Sequence[Case]) -> int:
    """Atualiza `adjudication.csv` com os conflitos e os casos reprovados na auditoria.

    Returns:
        Quantidade de casos na planilha. As decisões ainda válidas são mantidas.
    """
    rows = []
    for case in cases:
        if not (case.in_conflict or case.decision or case.audit is False):
            continue
        row = {"id": case.id, "text": case.text, "reason": case.reason}
        for side, vote in zip("ab", case.votes, strict=True):
            row[f"label_{side}"] = vote.label if vote else ""
            row[f"answer_{side}"] = vote.answer if vote else ""
        if case.decision:
            row |= {"label": case.decision.label, "answer": case.decision.answer}
        rows.append(row)
    if rows or path.exists():
        write_csv(path, DECISION_COLUMNS, rows)
    return len(rows)


def write_audit(path: Path, cases: Sequence[Case]) -> None:
    """Atualiza `audit.csv` com os casos sorteados que já têm referência."""
    sample = set(audit_sample(c.id for c in cases))
    rows = [
        {
            "id": case.id,
            "text": case.text,
            "context": case.context,
            "label": reference.label,
            "answer": reference.answer,
            "evidence": " | ".join(case.evidence),
            "ok": {True: "sim", False: "não", None: ""}[case.audit],
        }
        for case in cases
        if case.id in sample and (reference := case.reference) is not None
    ]
    write_csv(path, AUDIT_COLUMNS, rows)


def check_agreement(cases: Sequence[Case]) -> list[str]:
    """Pendência de concordância, medida antes da adjudicação."""
    result = cohen_kappa(label_pairs(cases))
    if result is None:
        return ["Ainda não há casos com o voto dos dois revisores."]
    kappa = result[2]
    if kappa is None:
        return ["Kappa indefinido: todos os votos caem numa única classe."]
    if kappa < MIN_KAPPA:
        return [
            f"Kappa de {kappa:.2f}, abaixo de {MIN_KAPPA:.2f}: revise a rubrica com os revisores "
            "e rotule de novo. Não remova os casos difíceis."
        ]
    return []


def check_decisions(cases: Sequence[Case]) -> list[str]:
    """Votos faltando, conflitos sem decisão e decisões sem motivo."""
    issues = missing_votes(cases)
    for case in cases:
        if case.in_conflict and case.decision is None:
            first, second = case.votes
            issues.append(f"{case.id}: decida em adjudication.csv ({first} × {second}).")
        if case.decision is not None and not case.reason:
            issues.append(f"{case.id}: registre o motivo da decisão.")
    return issues


def check_audit(cases: Sequence[Case]) -> list[str]:
    """Pareceres faltando e referências reprovadas pelo auditor."""
    sample = set(audit_sample(c.id for c in cases))
    picked = [c for c in cases if c.id in sample]
    issues = [
        f"{c.id}: o auditor precisa marcar sim ou não em audit.csv."
        for c in picked
        if c.audit is None and c.reference is not None
    ]
    issues += [
        f"{c.id}: sorteado para a auditoria, mas ainda sem referência."
        for c in picked
        if c.reference is None
    ]
    approved = sum(c.audit is True for c in picked)
    if not picked or approved / len(picked) < MIN_AUDIT_APPROVAL:
        issues += [
            f"{c.id}: reprovado pelo auditor; corrija em adjudication.csv e audite de novo."
            for c in picked
            if c.audit is False
        ]
    return issues


def main(argv: Sequence[str] | None = None) -> int:
    """Mede a concordância e atualiza as planilhas de decisão e de auditoria."""
    args = make_parser(__doc__).parse_args(argv)
    task = read_task(args.dir)
    cases = load_cases(args.dir, task)
    if result := cohen_kappa(label_pairs(cases)):
        observed, expected, kappa = result
        shown = "indefinido" if kappa is None else f"{kappa:.2f}"
        print(f"Kappa: {shown} (observado {observed:.0%}, esperado {expected:.0%})")
    if KINDS[task.kind].answer_name and (items := item_agreement(cases)) is not None:
        print(f"Itens em comum quando a classe é a mesma: {percent(items)} (F1)")
    print("Kappa mede consistência entre pessoas, não acerto.")
    if count := write_decisions(args.dir / "adjudication.csv", cases):
        print(f"{args.dir / 'adjudication.csv'}: {count} casos.")
    write_audit(args.dir / "audit.csv", cases)
    print(f"{args.dir / 'audit.csv'}: {len(audit_sample(c.id for c in cases))} casos sorteados.")
    votes = check_votes(args.dir, task, cases)
    issues = votes + check_agreement(cases) + check_decisions(cases) + check_audit(cases)
    return finish(issues, "Próximo: step6_freeze.py")


if __name__ == "__main__":
    run(main)
