"""Percorre os sete passos com o exemplo, resolvendo as pendências no caminho.

    python run_example.py --kind chatbot             # numa pasta temporária
    python run_example.py --kind rag --dir meu_teste # guarda os arquivos para você ver

Os tipos são os de `step1_task.py --list`. Mostra o fluxo inteiro de uma vez; para aprender,
faça passo a passo e resolva você mesmo.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

import step1_task
import step2_sample
import step3_rubric
import step4_label
import step5_adjudicate
import step6_freeze
import step7_test
from genai_eval import KINDS
from golden_io import (
    AUDIT_COLUMNS,
    DECISION_COLUMNS,
    SPLIT_COLUMNS,
    make_parser,
    read_csv,
    run,
    write_csv,
)

# Motivo da decisão de cada conflito dos exemplos. Em todos, vale o voto do revisor A.
REASONS = {
    "MSG-007": "Serviço parado vale mais que a menção à fatura.",
    "RET-007": "Devolução não responde se a garantia cobre água.",
    "RAG-006": "Citar também o prazo de 7 dias não torna a resposta errada.",
    "CHAT-008": "Risco à saúde está sempre no escopo: orientar e encaminhar é atender.",
    "RES-007": "O feriado explica a escolha, mas o leitor só precisa da data.",
    "NF-006": "O total é o valor a pagar; 500,00 é o subtotal.",
    "ROT-007": "O elogio à loja não apaga a queixa: valem os dois rótulos.",
    "NIV-007": "Há como contornar: o impacto é médio, apesar do tom.",
    "CMP-008": "Doze meses e um ano são o mesmo prazo.",
    "ENT-006": "Gerente é cargo, não nome de pessoa.",
    "GER-007": "O nome do projeto já identifica o assunto; não precisa do setor.",
    "FER-006": "O cliente quer a situação do pedido; não pediu atendente.",
}


def edit(path: Path, columns: Sequence[str], change: Callable[[dict[str, str]], None]) -> None:
    """Altera as linhas de uma planilha, no lugar do que a pessoa faria no Excel."""
    rows = read_csv(path)
    for row in rows:
        change(row)
    write_csv(path, columns, rows)


def adjudicate(row: dict[str, str]) -> None:
    """Preenche a decisão de um conflito."""
    if row["id"] in REASONS:
        row.update(label=row["label_a"], answer=row["answer_a"], reason=REASONS[row["id"]])


def reunite_groups(path: Path) -> None:
    """Corrige o vazamento: um grupo dividido entre conjuntos vai inteiro para o holdout."""
    places: dict[str, set[str]] = {}
    for row in read_csv(path):
        places.setdefault(row["group"], set()).add(row["split"])

    def move(row: dict[str, str]) -> None:
        if len(places[row["group"]]) > 1:
            row["split"] = "holdout"

    edit(path, SPLIT_COLUMNS, move)


def walk(folder: Path, kind: str) -> int:
    """Roda os passos em ordem, com as correções do exemplo entre eles."""
    base = ["--dir", str(folder)]

    def step(title: str, code: Callable[..., int], *extra: str) -> int:
        print(f"\n{'=' * 78}\n{title}\n{'=' * 78}")
        return code([*base, *extra])

    step("Passo 1 • Tarefa", step1_task.main, "--kind", kind, "--example")
    step("Passo 2 • Amostra", step2_sample.main)
    step("Passo 3 • Rubrica", step3_rubric.main)
    step("Passo 4 • Rótulos independentes", step4_label.main)
    step("Passo 5 • Conflitos e auditoria a resolver", step5_adjudicate.main)
    edit(folder / "adjudication.csv", DECISION_COLUMNS, adjudicate)
    step("Passo 5 • Depois das decisões", step5_adjudicate.main)
    edit(folder / "audit.csv", AUDIT_COLUMNS, lambda row: row.update(ok="sim"))
    step("Passo 5 • Depois da auditoria", step5_adjudicate.main)
    if step("Passo 6 • Conjuntos, gate e congelamento", step6_freeze.main):
        reunite_groups(folder / "splits.csv")
        step("Passo 6 • Depois de reunir os grupos divididos", step6_freeze.main)
    step("Passo 7 • Teste", step7_test.main, "--system", "system_example.py")
    print("\nO exemplo terminou. A linha de base não ser aprovada é o esperado.")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Roda o exemplo na pasta pedida ou numa temporária."""
    parser = make_parser(__doc__)
    parser.set_defaults(dir=None)
    parser.add_argument(
        "--kind", choices=tuple(KINDS), default="classification", help="tipo de caso"
    )
    args = parser.parse_args(argv)
    if args.dir is not None:
        return walk(args.dir, args.kind)
    with tempfile.TemporaryDirectory() as folder:
        return walk(Path(folder) / "exemplo", args.kind)


if __name__ == "__main__":
    run(main)
