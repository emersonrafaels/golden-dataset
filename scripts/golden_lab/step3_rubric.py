"""Passo 3: escreva a rubrica.

Cria o `rubric.md` com uma seção por classe da tarefa. Na segunda vez, confere se toda
classe foi explicada e se não sobrou texto do modelo.

    python step3_rubric.py --dir meu_golden
"""

from __future__ import annotations

from collections.abc import Sequence

from genai_eval import KINDS
from golden_io import Task, finish, make_parser, read_rubric, read_task, run

PLACEHOLDER = "(preencha)"


def template(task: Task) -> str:
    """Modelo de rubrica com as classes do `task.json`."""
    sections = "\n\n".join(
        f"## {label}\n\n{description}\n\n- Quando usar: {PLACEHOLDER}\n- Exemplo: {PLACEHOLDER}"
        for label, description in task.labels.items()
    )
    return (
        f"# Rubrica\n\n{KINDS[task.kind].rubric}\n\n{sections}\n\n## Nunca pode ser trocado\n\n"
        f"- {PLACEHOLDER}\n\n## Evidência mínima\n\n- {PLACEHOLDER}\n"
    )


def check_rubric(text: str, task: Task) -> list[str]:
    """Pendências da rubrica."""
    if not text:
        return ["rubric.md: escreva a rubrica."]
    issues = [f"rubric.md: explique a classe {name}." for name in task.labels if name not in text]
    if pending := text.count(PLACEHOLDER):
        issues.append(f'rubric.md: {pending} trechos ainda com "{PLACEHOLDER}".')
    return issues


def main(argv: Sequence[str] | None = None) -> int:
    """Cria ou confere o `rubric.md`."""
    args = make_parser(__doc__).parse_args(argv)
    task = read_task(args.dir)
    path = args.dir / "rubric.md"
    if not path.exists():
        path.write_text(template(task), encoding="utf-8")
        print(f"Criei {path}. Complete com as regras e os exemplos da sua tarefa.")
    text = read_rubric(args.dir)
    print(f"Rubrica com {len(text.split())} palavras.")
    print("Teste: duas pessoas chegam à mesma resposta lendo só este texto?")
    return finish(check_rubric(text, task), "Próximo: step4_label.py")


if __name__ == "__main__":
    run(main)
