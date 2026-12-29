"""Passo 2: desenhe a amostra.

Sorteia o núcleo representativo a partir dos dados da operação e junta os casos de
desafio que você escolheu. Grava tudo em `cases.csv`.

Quando o tipo de caso pede uma lista de apoio (documentos, rótulos, tipos de entidade ou
ferramentas), ponha-a em `corpus.csv` (`id` e `text`): o passo 4 confere se a referência cita
o que existe.

    python step2_sample.py --dir meu_golden --input operacao.csv --id-col item_id \\
        --text-col item_name --context-col unit --size 200 --challenge desafio.csv
    python step2_sample.py --dir meu_golden          # confere o cases.csv existente
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from genai_eval import KINDS, SUITES, leak_key
from golden_io import (
    CASE_COLUMNS,
    Case,
    LabError,
    finish,
    load_cases,
    make_parser,
    read_corpus,
    read_csv,
    read_task,
    run,
    write_csv,
)


def draw(rows: Sequence[dict[str, str]], size: int, seed: int) -> list[dict[str, str]]:
    """Amostra aleatória simples e reproduzível, na ordem original.

    Todo registro tem a mesma chance de entrar: é isso que permite ao núcleo estimar a
    operação. Se sortear mais dos raros, os resultados precisam de pesos.
    """
    picked = random.Random(seed).sample(range(len(rows)), min(size, len(rows)))
    return [rows[i] for i in sorted(picked)]


def pick_columns(
    path: Path,
    id_col: str,
    text_col: str,
    context_col: str | None,
    group_col: str | None,
    proposal_col: str | None,
) -> list[dict[str, str]]:
    """Lê o CSV de origem e renomeia as colunas para as do kit.

    Raises:
        LabError: Se uma coluna pedida não existir.
    """
    rows = read_csv(path)
    names = {
        "id": id_col,
        "text": text_col,
        "context": context_col,
        "group": group_col,
        "proposal": proposal_col,
    }
    for column in filter(None, names.values()):
        if rows and column not in rows[0]:
            raise LabError(f'{path}: não há coluna "{column}"; existem {", ".join(rows[0])}')
    return [{key: row[col] if col else "" for key, col in names.items()} for row in rows]


def check_cases(cases: Sequence[Case]) -> list[str]:
    """Pendências da amostra."""
    issues = [f"{c.id}: falta o texto do caso." for c in cases if not c.text]
    issues += [
        f'{c.id}: recorte "{c.suite}" inválido; use core ou challenge.'
        for c in cases
        if c.suite not in SUITES
    ]
    present = {c.suite for c in cases}
    issues += [
        f"{name}: nenhum caso ({key})." for key, name in SUITES.items() if key not in present
    ]
    return issues


def main(argv: Sequence[str] | None = None) -> int:
    """Sorteia a amostra ou confere a existente."""
    parser = make_parser(__doc__)
    parser.add_argument("--input", type=Path, help="CSV da operação, de onde sai o núcleo")
    parser.add_argument("--challenge", type=Path, help="CSV com os casos de desafio")
    parser.add_argument("--id-col", default="id")
    parser.add_argument("--text-col", default="text")
    parser.add_argument("--context-col", help="coluna de contexto (ex.: unidade ou histórico)")
    parser.add_argument("--group-col", help="coluna que agrupa casos ligados (ex.: obra)")
    parser.add_argument("--proposal-col", help="coluna com a referência sugerida, se houver")
    parser.add_argument("--size", type=int, default=100, help="tamanho do núcleo (padrão: 100)")
    parser.add_argument("--seed", type=int, default=42, help="semente do sorteio (padrão: 42)")
    parser.add_argument("--force", action="store_true", help="substitui o cases.csv existente")
    args = parser.parse_args(argv)
    task = read_task(args.dir)
    path = args.dir / "cases.csv"

    if args.input or args.challenge:
        if path.exists() and not args.force:
            raise LabError(f"{path} já existe; use --force para substituir")
        columns = (
            args.id_col,
            args.text_col,
            args.context_col,
            args.group_col,
            args.proposal_col,
        )
        rows: list[dict[str, str]] = []
        if args.input:
            population = pick_columns(args.input, *columns)
            core = draw(population, args.size, args.seed)
            rows += [{**row, "suite": "core"} for row in core]
            print(f"Núcleo: {len(core)} de {len(population)} registros (semente {args.seed}).")
        if args.challenge:
            hard = pick_columns(args.challenge, *columns)
            taken = {row["id"] for row in hard}
            rows = [row for row in rows if row["id"] not in taken]
            rows += [{**row, "suite": "challenge"} for row in hard]
        write_csv(path, CASE_COLUMNS, rows)
        print(f"Gravei {path}.")

    cases = load_cases(args.dir, task)
    counts = Counter(c.suite for c in cases)
    print(f"\nCasos: {len(cases)}")
    for key, name in SUITES.items():
        print(f"  {name}: {counts[key]}")
    if name := KINDS[task.kind].corpus_name:
        corpus = read_corpus(args.dir)
        print(f"{name}: {len(corpus) or 'nenhum; crie o corpus.csv com id e text'}")
    texts = Counter(leak_key(c.text, c.context) for c in cases)
    repeated = [text for text, n in texts.items() if n > 1]
    if repeated:
        print(f"Atenção: {len(repeated)} textos repetidos; deixe-os no mesmo grupo.")
    if missing := sum(not c.group for c in cases):
        print(
            f'Falta a coluna "group" em {missing} casos. Dê o mesmo nome a casos da mesma origem '
            "ou família: o passo 6 mantém cada grupo num só conjunto."
        )
    issues = check_cases(cases)
    if KINDS[task.kind].context_required:
        name = KINDS[task.kind].context_name
        issues += [f'{c.id}: preencha "context" ({name}).' for c in cases if not c.context]
    return finish(issues, "Próximo: step3_rubric.py")


if __name__ == "__main__":
    run(main)
