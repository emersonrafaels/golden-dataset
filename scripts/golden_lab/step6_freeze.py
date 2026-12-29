"""Passo 6: separe e congele.

Distribui os grupos entre desenvolvimento, memória e holdout (`splits.csv`), roda os seis
controles de qualidade e, se todos passarem, grava uma versão que não muda mais.

    python step6_freeze.py --dir meu_golden              # propõe os conjuntos e audita
    python step6_freeze.py --dir meu_golden --resplit    # refaz a divisão
    python step6_freeze.py --dir meu_golden --check      # audita sem congelar

A versão fica em `versions/v<N>/`, com a base, os rótulos, a ficha e as entradas do
holdout sem as respostas.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from genai_eval import KINDS, SUITES, leak_key, normalize
from golden_io import (
    SPLIT_COLUMNS,
    SPLITS,
    Case,
    Task,
    load_cases,
    make_parser,
    read_corpus,
    read_rubric,
    read_task,
    run,
    write_csv,
    write_json,
)
from step1_task import check_task
from step3_rubric import check_rubric
from step4_label import check_votes
from step5_adjudicate import (
    check_agreement,
    check_audit,
    check_decisions,
    cohen_kappa,
    label_pairs,
)

SPLIT_ATTEMPTS = 500


@dataclass(frozen=True)
class Control:
    """Um dos seis controles do gate de dados."""

    id: str
    name: str
    issues: list[str]

    @property
    def ok(self) -> bool:
        """O controle passa quando não há pendências."""
        return not self.issues


# -- Conjuntos ---------------------------------------------------------------------------


def check_coverage(cases: Sequence[Case], task: Task) -> list[str]:
    """Todas as classes pontuáveis e os dois recortes precisam estar no holdout."""
    holdout = [
        c
        for c in cases
        if c.split == "holdout" and c.reference and c.reference.label in task.scored_labels
    ]
    labels, suites = {c.reference.label for c in holdout}, {c.suite for c in holdout}
    issues = [f"Holdout sem casos da classe {n}." for n in task.scored_labels if n not in labels]
    issues += [f"Holdout sem casos pontuáveis: {n}." for k, n in SUITES.items() if k not in suites]
    return issues


def propose_splits(
    cases: Sequence[Case], task: Task, holdout: float, memory: float, seed: int
) -> None:
    """Distribui grupos inteiros entre os conjuntos, procurando cobrir o holdout.

    Tenta várias ordens e fica com a primeira em que o holdout tem todas as classes e os
    dois recortes. A escolha olha só para os rótulos, nunca para o resultado de um sistema.

    Args:
        cases: Casos; o `split` de cada um é preenchido.
        task: Tarefa, com as classes.
        holdout: Fração dos casos no holdout.
        memory: Fração dos casos na memória de exemplos.
        seed: Semente do sorteio.
    """
    groups: dict[str, list[Case]] = defaultdict(list)
    for case in cases:
        # Sem grupo, casos de mesmo texto ainda andam juntos.
        text = leak_key(case.text, case.context)
        groups[normalize(case.group) or f"texto:{text}"].append(case)
    rng = random.Random(seed)
    names = sorted(groups)
    targets = {"holdout": holdout * len(cases), "memory": memory * len(cases)}
    for _ in range(SPLIT_ATTEMPTS):
        rng.shuffle(names)
        sizes: Counter[str] = Counter()
        for name in names:
            split = next((s for s, limit in targets.items() if sizes[s] < limit), "dev")
            sizes[split] += len(groups[name])
            for case in groups[name]:
                case.split = split
        if not check_coverage(cases, task):
            return


def check_leakage(cases: Sequence[Case], task: Task) -> list[str]:
    """Nenhum grupo e nenhum texto pode aparecer em dois conjuntos."""
    issues = [f'{c.id}: preencha "group" em cases.csv.' for c in cases if not c.group]
    issues += [
        f'{c.id}: conjunto "{c.split}" inválido em splits.csv; use {", ".join(SPLITS)}.'
        for c in cases
        if c.split not in SPLITS
    ]
    groups: dict[str, set[str]] = defaultdict(set)
    texts: dict[str, set[str]] = defaultdict(set)
    for case in cases:
        if case.split in SPLITS:
            texts[leak_key(case.text, case.context)].add(case.split)
            if case.group:
                groups[normalize(case.group)].add(case.split)
    for what, found in (("O grupo", groups), ("O texto", texts)):
        issues += [
            f'{what} "{name}" está em {" × ".join(SPLITS[s] for s in SPLITS if s in splits)}.'
            for name, splits in sorted(found.items())
            if len(splits) > 1
        ]
    return issues


# -- Gate --------------------------------------------------------------------------------


def audit_dataset(folder: Path, task: Task, cases: Sequence[Case]) -> list[Control]:
    """Roda os seis controles. Medem a saúde da base, não a do modelo."""
    votes = check_votes(folder, task, cases)
    rubric = check_rubric(read_rubric(folder), task)
    texts = [f"{c.id}: falta o texto do caso." for c in cases if not c.text]
    return [
        Control("completeness", "Completude e validade", check_task(task) + rubric + texts + votes),
        Control("coverage", "Cobertura dos estratos críticos", check_coverage(cases, task)),
        Control("leakage", "Vazamento entre conjuntos", check_leakage(cases, task)),
        Control("agreement", "Concordância de Cohen (Kappa)", check_agreement(cases)),
        Control("audit", "Correção na auditoria independente", check_audit(cases)),
        Control("pending", "Pendências de adjudicação", check_decisions(cases)),
    ]


# -- Congelamento ------------------------------------------------------------------------


def content_hash(content: dict[str, Any]) -> str:
    """SHA-256 da tarefa, da rubrica, dos casos e da base de apoio: qualquer mudança aparece."""
    kept = {key: content[key] for key in ("task", "rubric", "cases", "corpus")}
    # As chaves são ordenadas abaixo, mas numa escala a ordem das classes tem significado.
    kept["label_order"] = list(content["task"]["labels"])
    raw = json.dumps(kept, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def freeze(folder: Path, task: Task, cases: Sequence[Case]) -> Path:
    """Grava a próxima versão e devolve a pasta dela."""
    root = folder / "versions"
    taken = [int(p.name[1:]) for p in root.glob("v*") if re.fullmatch(r"v\d+", p.name)]
    version = f"v{max(taken, default=0) + 1}"
    result = cohen_kappa(label_pairs(cases))
    content: dict[str, Any] = {
        "version": version,
        "frozen_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "kappa": result[2] if result else None,
        "task": asdict(task),
        "rubric": read_rubric(folder),
        "corpus": read_corpus(folder),
        "cases": [{**asdict(c), "reference": asdict(c.reference)} for c in cases],
    }
    # Passa pelo JSON para o hash ser calculado sobre o mesmo que será lido depois.
    content = json.loads(json.dumps(content))
    content["sha256"] = content_hash(content)

    target = root / version
    target.mkdir(parents=True)
    rows = [{**case, **case["reference"]} for case in content["cases"]]
    write_csv(
        target / "labels.csv",
        ("id", "text", "context", "suite", "split", "label", "answer"),
        rows,
    )
    holdout = [row for row in rows if row["split"] == "holdout"]
    write_csv(target / "inputs_holdout.csv", ("id", "text", "context"), holdout)
    (target / "card.md").write_text(dataset_card(content), encoding="utf-8")
    write_json(target / "golden_set.json", content)
    return target


def dataset_card(content: dict[str, Any]) -> str:
    """Ficha do dataset: propósito, composição e limites."""
    task, cases = content["task"], content["cases"]

    def lines(names: dict[str, str], values: list[str]) -> str:
        counts = Counter(values)
        return "\n".join(f"- {name}: {counts[key]}" for key, name in names.items())

    labels = {name: name for name in task["labels"]}
    return f"""# Golden Dataset {content["version"]}

{task["question"]}

- Tipo: {KINDS[task["kind"]].name}
- Responsável: {task["owner"]}
- Congelado em: {content["frozen_at"]}
- SHA-256: `{content["sha256"]}`
- Erro impeditivo: {task["critical_error"]}
- Critérios: acerto mínimo de {task["min_accuracy"]:.0%} no núcleo e no máximo
  {task["max_critical_errors"]} erros impeditivos
- Acerto: {KINDS[task["kind"]].pass_rule}

## Composição ({len(cases)} casos)

{lines(labels, [c["reference"]["label"] for c in cases])}

{lines(SPLITS, [c["split"] for c in cases])}

{lines(SUITES, [c["suite"] for c in cases])}

- Kappa antes da adjudicação: {content["kappa"]:.2f}
- Casos adjudicados: {sum(c["decision"] is not None for c in cases)}

## Rubrica

{content["rubric"]}

## Limites

- Concordância entre revisores não prova que o rótulo está correto.
- O holdout não calibra, não vira exemplo e não altera prompt.
- Qualquer correção gera uma nova versão.
"""


def main(argv: Sequence[str] | None = None) -> int:
    """Separa, audita e congela."""
    parser = make_parser(__doc__)
    parser.add_argument("--resplit", action="store_true", help="refaz o splits.csv")
    parser.add_argument("--check", action="store_true", help="só audita, sem congelar")
    parser.add_argument("--holdout", type=float, default=0.6, help="fração (padrão: 0.6)")
    parser.add_argument("--memory", type=float, default=0.2, help="fração (padrão: 0.2)")
    parser.add_argument("--seed", type=int, default=42, help="semente (padrão: 42)")
    args = parser.parse_args(argv)
    if args.holdout <= 0 or args.memory < 0 or args.holdout + args.memory > 1:
        parser.error("--holdout e --memory são frações que somam no máximo 1")
    task = read_task(args.dir)
    cases = load_cases(args.dir, task)

    path = args.dir / "splits.csv"
    if args.resplit or not path.exists():
        propose_splits(cases, task, args.holdout, args.memory, args.seed)
        write_csv(path, SPLIT_COLUMNS, [asdict(c) for c in cases])
        print(f"Gravei {path} com grupos inteiros em cada conjunto. Revise se quiser.")
    counts = Counter(c.split for c in cases)
    print(" • ".join(f"{name}: {counts[key]}" for key, name in SPLITS.items()))

    print("\nGate do dataset")
    controls = audit_dataset(args.dir, task, cases)
    for control in controls:
        print(f"  {'✓' if control.ok else '✕'} {control.name}")
        for issue in control.issues:
            print(f"      {issue}")
    if not all(control.ok for control in controls):
        print("\nBloqueado: resolva os pontos acima e rode de novo.")
        return 1
    if args.check:
        print("\n✓ Pronto para congelar.")
        return 0
    target = freeze(args.dir, task, cases)
    print(f"\n✓ Versão congelada em {target}.")
    print("Próximo: step7_test.py")
    return 0


if __name__ == "__main__":
    run(main)
