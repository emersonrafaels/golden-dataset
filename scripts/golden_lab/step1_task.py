"""Passo 1: defina a tarefa.

Escolha o tipo de caso (`--kind`) e crie o `task.json` com a pergunta, o erro que não pode
passar, as classes possíveis e os critérios de aprovação. Na segunda vez, confere o que
você preencheu.

    python step1_task.py --list                                      # mostra os tipos
    python step1_task.py --dir meu_golden --kind chatbot             # modelo para preencher
    python step1_task.py --dir meu_golden --kind chatbot --example   # começa pelo exemplo
"""

from __future__ import annotations

import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from genai_eval import KINDS, Kind
from golden_io import LabError, Task, finish, make_parser, read_task, run, write_json

EXAMPLES = Path(__file__).parent / "examples"


def template(kind: Kind) -> dict[str, Any]:
    """Modelo do `task.json` para um tipo de caso; troque as classes pelas suas."""
    content: dict[str, Any] = {
        "kind": kind.id,
        "question": "",
        "unit_of_analysis": "",
        "critical_error": "",
        "owner": "",
        "labels": kind.labels,
        # Classe que recusa: responder quando ela era a certa é erro impeditivo.
        "negative_label": kind.negative_label,
        # Classe de abstenção: fica na base, mas fora da nota. Use null se não houver.
        "abstain_label": kind.abstain_label,
        # Classe que não pode ser perdida: errar um caso dela é erro impeditivo.
        "critical_label": kind.critical_label,
        # Critérios fixados antes de qualquer resultado.
        "min_accuracy": 0.8,
        "max_critical_errors": 0,
    }
    if kind.scorer == "ranking":
        content["top_k"] = 5
    return content


def check_task(task: Task) -> list[str]:
    """Pendências do contrato da avaliação."""
    required = {
        "question": "a pergunta que a base precisa responder",
        "unit_of_analysis": "o que é um caso",
        "critical_error": "o erro que não pode passar",
        "owner": "quem responde por esta versão",
    }
    issues = [
        f'task.json: preencha "{name}" ({what}).'
        for name, what in required.items()
        if not getattr(task, name)
    ]
    if len(task.scored_labels) < 2:
        issues.append('task.json: "labels" precisa de pelo menos duas classes além da abstenção.')
    return issues


def main(argv: Sequence[str] | None = None) -> int:
    """Cria ou confere o `task.json`."""
    parser = make_parser(__doc__)
    parser.add_argument(
        "--kind",
        choices=tuple(KINDS),
        default="classification",
        help="tipo de caso (padrão: classification)",
    )
    parser.add_argument("--example", action="store_true", help="copia o exemplo didático do tipo")
    parser.add_argument("--list", action="store_true", help="mostra os tipos de caso e sai")
    args = parser.parse_args(argv)
    if args.list:
        for kind in KINDS.values():
            print(f"{kind.id:<15} {kind.name}: {kind.summary}")
        return 0
    path = args.dir / "task.json"

    if args.example:
        if args.dir.exists() and any(args.dir.iterdir()):
            raise LabError(f"{args.dir} já tem arquivos; escolha outra pasta em --dir")
        shutil.copytree(EXAMPLES / args.kind, args.dir, dirs_exist_ok=True)
        print(f"Exemplo copiado para {args.dir}.")
        print("Os votos são didáticos, não de especialistas, e há problemas para você resolver.")
    elif not path.exists():
        write_json(path, template(KINDS[args.kind]))
        print(f"Criei {path}. Preencha os campos e troque as classes pelas da sua tarefa.")
        print(f"Exemplo de pergunta: {KINDS[args.kind].question}")

    task = read_task(args.dir)
    kind = KINDS[task.kind]
    print(f"\nTipo: {kind.name}")
    print(f"Pergunta: {task.question or '(vazia)'}")
    print(f"Classes: {', '.join(task.labels)}")
    print(
        f"Critérios: acerto mínimo de {task.min_accuracy:.0%} no núcleo e no máximo "
        f"{task.max_critical_errors} erros impeditivos."
    )
    print(f"Acerto: {kind.pass_rule}")
    print(f"Erro impeditivo: {kind.critical_rule}")
    return finish(check_task(task), "Próximo: step2_sample.py")


if __name__ == "__main__":
    run(main)
