"""Passo 4: rotule de forma independente.

Gera uma planilha por revisor (`votes_a.csv` e `votes_b.csv`), cada uma em ordem própria.
Envie só a planilha de cada um. Depois de preenchidas, rode de novo para conferir.

    python step4_label.py --dir meu_golden

Colunas a preencher: `label` (classe), `answer` (a referência, na escrita que o script
mostra) e `evidence` (o fato que sustenta o voto). A coluna `answer` já vem com a
`proposal` do `cases.csv`, se houver: o revisor confirma ou corrige.

Se a referência cita documentos, rótulos, tipos ou ferramentas, eles são conferidos contra o
`corpus.csv`.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from pathlib import Path

from genai_eval import KINDS, answer_issues
from golden_io import (
    VOTE_COLUMNS,
    Case,
    Task,
    finish,
    load_cases,
    make_parser,
    read_corpus,
    read_csv,
    read_task,
    run,
    write_csv,
)


def update_sheet(path: Path, cases: Sequence[Case], seed: int) -> int:
    """Cria a planilha do revisor ou acrescenta os casos que faltam nela.

    Returns:
        Quantidade de linhas incluídas; os votos já preenchidos não mudam.
    """
    rows = read_csv(path) if path.exists() else []
    known = {row["id"] for row in rows}
    new = [
        {"id": c.id, "text": c.text, "context": c.context, "answer": c.proposal}
        for c in cases
        if c.id not in known
    ]
    # Ordem diferente por revisor: o cansaço não recai nos mesmos casos.
    random.Random(seed).shuffle(new)
    if new:
        write_csv(path, VOTE_COLUMNS, [*rows, *new])
    return len(new)


def missing_votes(cases: Sequence[Case]) -> list[str]:
    """Votos que ainda faltam."""
    return [
        f"{case.id}: falta o voto do revisor {name}."
        for case in cases
        for name, vote in zip("AB", case.votes, strict=True)
        if vote is None
    ]


def check_votes(folder: Path, task: Task, cases: Sequence[Case]) -> list[str]:
    """Votos e decisões com classe ou referência inválida e casos sem evidência."""
    issues = []
    corpus = read_corpus(folder)
    for case in cases:
        # dict: a mesma resposta errada nos dois votos aparece uma vez só.
        for vote in dict.fromkeys(v for v in (*case.votes, case.decision) if v is not None):
            found = answer_issues(task, vote.label, vote.answer, corpus)
            issues += [f"{case.id}: {issue}" for issue in found]
        if not case.evidence:
            issues.append(f"{case.id}: registre a evidência que sustenta o rótulo.")
    return issues


def main(argv: Sequence[str] | None = None) -> int:
    """Gera e confere as planilhas dos dois revisores."""
    args = make_parser(__doc__).parse_args(argv)
    task = read_task(args.dir)
    cases = load_cases(args.dir, task)
    for seed, name in enumerate("ab", start=1):
        path = args.dir / f"votes_{name}.csv"
        if added := update_sheet(path, cases, seed):
            print(f"{path}: {added} casos para rotular.")
    cases = load_cases(args.dir, task)
    for index, name in enumerate("AB"):
        done = sum(c.votes[index] is not None for c in cases)
        print(f"Revisor {name}: {done} de {len(cases)} votos.")
    hint = KINDS[task.kind].answer_hint or "deixe em branco; aqui basta a classe"
    print(f"Coluna answer: {hint}")
    print("Não mostre a um revisor o voto do outro nem a resposta do sistema avaliado.")
    issues = missing_votes(cases) + check_votes(args.dir, task, cases)
    return finish(issues, "Próximo: step5_adjudicate.py")


if __name__ == "__main__":
    run(main)
