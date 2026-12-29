"""Leitura e gravação dos arquivos do Golden Lab, comum aos sete passos.

Só usa a biblioteca padrão. Para levar o kit a outro projeto, copie esta pasta inteira.

Os CSVs saem com ";" e BOM para abrir direto no Excel em português. Na leitura, vírgula
ou ponto e vírgula servem, em UTF-8 ou no padrão antigo do Windows.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from genai_eval import KINDS, Spec, answer_key, normalize

DEFAULT_DIR = Path("meu_golden")
SPLITS = {"dev": "Desenvolvimento", "memory": "Memória", "holdout": "Holdout"}

CASE_COLUMNS = ("id", "text", "context", "suite", "group", "proposal")
CORPUS_COLUMNS = ("id", "text")
VOTE_COLUMNS = ("id", "text", "context", "label", "answer", "evidence")
DECISION_COLUMNS = (
    "id",
    "text",
    "label_a",
    "answer_a",
    "label_b",
    "answer_b",
    "label",
    "answer",
    "reason",
)
AUDIT_COLUMNS = ("id", "text", "context", "label", "answer", "evidence", "ok")
SPLIT_COLUMNS = ("id", "text", "group", "split")

_YES = {"sim", "s", "ok", "x", "1", "true"}
_NO = {"nao", "n", "0", "false"}


class LabError(Exception):
    """Problema que impede o passo de rodar; a mensagem diz como resolver."""


# -- CSV e JSON --------------------------------------------------------------------------


def read_csv(path: Path) -> list[dict[str, str]]:
    """Lê um CSV como texto, descobrindo o separador e a codificação.

    Raises:
        LabError: Se o arquivo não existir.
    """
    if not path.exists():
        raise LabError(f"arquivo não encontrado: {path}")
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252")
    header = text.split("\n", 1)[0]
    delimiter = ";" if header.count(";") > header.count(",") else ","
    rows = csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter)
    return [
        {key.strip(): (value or "").strip() for key, value in row.items() if key} for row in rows
    ]


def write_csv(path: Path, columns: Sequence[str], rows: Iterable[dict[str, Any]]) -> None:
    """Grava um CSV que o Excel em português abre com dois cliques.

    Raises:
        LabError: Se o arquivo estiver aberto em outro programa.
    """
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, columns, delimiter=";", extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.write_bytes(buffer.getvalue().encode("utf-8-sig"))
    except PermissionError as exc:
        raise LabError(f"não consegui gravar {path}; feche o arquivo no Excel") from exc


def write_json(path: Path, content: Any) -> None:
    """Grava um JSON legível em UTF-8."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# -- Tarefa ------------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class Task(Spec):
    """Conteúdo do `task.json`: o que se avalia e com quais critérios."""

    question: str
    unit_of_analysis: str
    critical_error: str
    owner: str


def read_task(folder: Path) -> Task:
    """Lê o `task.json`.

    Raises:
        LabError: Se o arquivo faltar, não for um JSON válido ou tiver campo inválido.
    """
    path = folder / "task.json"
    if not path.exists():
        raise LabError(f"{path} não existe; comece pelo step1_task.py")
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        labels = {str(k): str(v) for k, v in raw["labels"].items()}
        task = Task(
            kind=str(raw.get("kind", "classification")),
            question=str(raw.get("question", "")).strip(),
            unit_of_analysis=str(raw.get("unit_of_analysis", "")).strip(),
            critical_error=str(raw.get("critical_error", "")).strip(),
            owner=str(raw.get("owner", "")).strip(),
            labels=labels,
            negative_label=raw.get("negative_label") or None,
            abstain_label=raw.get("abstain_label") or None,
            critical_label=raw.get("critical_label") or None,
            min_accuracy=float(raw["min_accuracy"]),
            max_critical_errors=int(raw["max_critical_errors"]),
            top_k=int(raw.get("top_k", 5)),
        )
    except json.JSONDecodeError as exc:
        raise LabError(f"{path} não é um JSON válido (linha {exc.lineno}): {exc.msg}") from exc
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise LabError(f"{path}: campo ausente ou inválido ({exc})") from exc
    if task.kind not in KINDS:
        raise LabError(f'{path}: tipo "{task.kind}" desconhecido; use {", ".join(KINDS)}')
    if not task.positive_labels:
        raise LabError(f'{path}: "labels" precisa de uma classe além da recusa e da abstenção')
    if task.top_k < 1:
        raise LabError(f'{path}: "top_k" precisa ser 1 ou mais')
    for name in (task.negative_label, task.abstain_label, task.critical_label):
        if name is not None and name not in labels:
            raise LabError(f'{path}: a classe "{name}" não está em "labels"')
    if not 0 < task.min_accuracy < 1:
        raise LabError(f'{path}: "min_accuracy" precisa ficar entre 0 e 1 (ex.: 0.8)')
    return task


def read_rubric(folder: Path) -> str:
    """Texto do `rubric.md` ("" se ainda não existir)."""
    path = folder / "rubric.md"
    return path.read_text(encoding="utf-8-sig").strip() if path.exists() else ""


def read_corpus(folder: Path) -> dict[str, str]:
    """Documentos, rótulos, tipos ou ferramentas do `corpus.csv`, por ID; vazio se não existir.

    Raises:
        LabError: Se houver ID vazio ou repetido.
    """
    path = folder / "corpus.csv"
    corpus: dict[str, str] = {}
    for line, row in enumerate(read_csv(path) if path.exists() else [], start=2):
        name = row.get("id", "")
        if not name or name in corpus:
            raise LabError(f"{path}, linha {line}: ID vazio ou repetido ({name!r})")
        corpus[name] = row.get("text", "")
    return corpus


# -- Casos -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Vote:
    """Um julgamento: a classe e, se couber, a referência (item, fatos, campos...)."""

    label: str
    answer: str = ""

    def same_as(self, other: Vote) -> bool:
        """Mesma classe e mesma referência (ignora caixa, acento e ordem dos itens)."""
        return self.label == other.label and answer_key(self.answer) == answer_key(other.answer)

    def __str__(self) -> str:
        return f"{self.label}: {self.answer}" if self.answer else self.label


@dataclass
class Case:
    """Um caso com tudo o que os arquivos da pasta dizem sobre ele."""

    id: str
    text: str
    context: str = ""
    suite: str = "core"
    group: str = ""
    proposal: str = ""  # referência sugerida por quem criou o caso
    split: str = ""
    votes: tuple[Vote | None, Vote | None] = (None, None)
    evidence: list[str] = field(default_factory=list)
    decision: Vote | None = None
    reason: str = ""
    audit: bool | None = None

    @property
    def in_conflict(self) -> bool:
        """Os dois revisores votaram e discordaram."""
        first, second = self.votes
        return first is not None and second is not None and not first.same_as(second)

    @property
    def reference(self) -> Vote | None:
        """Referência final: a decisão registrada ou o consenso; None se não houver."""
        if self.decision is not None:
            return self.decision
        first, second = self.votes
        return first if first is not None and second is not None and not self.in_conflict else None


def parse_vote(task: Task, label: str, answer: str) -> Vote | None:
    """Voto a partir das colunas do CSV; None se a classe estiver vazia."""
    if not label:
        return None
    name = task.canonical(label)
    return Vote(name, answer if task.takes_answer(name) else "")


def load_cases(folder: Path, task: Task) -> list[Case]:
    """Junta `cases.csv` com votos, decisões, auditoria e conjuntos já existentes.

    Uma decisão só vale enquanto os votos forem os que ela resolveu, e um parecer da
    auditoria só vale enquanto a referência for a que o auditor viu.

    Raises:
        LabError: Se faltar o `cases.csv` ou houver ID vazio ou repetido.
    """
    path = folder / "cases.csv"
    if not path.exists():
        raise LabError(f"{path} não existe; monte a amostra com o step2_sample.py")
    cases: dict[str, Case] = {}
    for line, row in enumerate(read_csv(path), start=2):
        case_id = row.get("id", "")
        if not case_id or case_id in cases:
            raise LabError(f"{path}, linha {line}: ID vazio ou repetido ({case_id!r})")
        cases[case_id] = Case(
            id=case_id,
            text=row.get("text", ""),
            context=row.get("context", ""),
            suite=row.get("suite", "") or "core",
            group=row.get("group", ""),
            proposal=row.get("proposal", ""),
        )

    sheets = [_by_id(folder / f"votes_{name}.csv") for name in "ab"]
    decisions, audits, splits = (
        _by_id(folder / name) for name in ("adjudication.csv", "audit.csv", "splits.csv")
    )
    for case in cases.values():
        rows = [sheet.get(case.id, {}) for sheet in sheets]
        first, second = (
            parse_vote(task, row.get("label", ""), row.get("answer", "")) for row in rows
        )
        case.votes = (first, second)
        case.evidence = list(dict.fromkeys(r["evidence"] for r in rows if r.get("evidence")))
        case.split = splits.get(case.id, {}).get("split", "").lower()
        if (row := decisions.get(case.id)) and decision_is_current(task, case, row):
            case.decision = parse_vote(task, row.get("label", ""), row.get("answer", ""))
            case.reason = row.get("reason", "")
        if (row := audits.get(case.id)) and case.reference is not None:
            seen = parse_vote(task, row.get("label", ""), row.get("answer", ""))
            answer = normalize(row.get("ok", ""))
            if seen is not None and seen.same_as(case.reference) and answer in _YES | _NO:
                case.audit = answer in _YES
    return list(cases.values())


def decision_is_current(task: Task, case: Case, row: dict[str, str]) -> bool:
    """A linha de `adjudication.csv` foi escrita para os votos atuais do caso?"""
    for vote, side in zip(case.votes, "ab", strict=True):
        seen = parse_vote(task, row.get(f"label_{side}", ""), row.get(f"answer_{side}", ""))
        if (vote is None) != (seen is None):
            return False
        if vote is not None and seen is not None and not vote.same_as(seen):
            return False
    return True


def _by_id(path: Path) -> dict[str, dict[str, str]]:
    """Linhas de um CSV por ID; vazio se o arquivo ainda não existir."""
    return {row.get("id", ""): row for row in read_csv(path)} if path.exists() else {}


# -- Linha de comando ----------------------------------------------------------------------


def make_parser(description: str | None) -> argparse.ArgumentParser:
    """Argumentos comuns: `--dir`, a pasta do dataset em construção."""
    # Consoles do Windows em cp1252 não imprimem "✓" nem "κ".
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description=description, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--dir",
        type=Path,
        default=DEFAULT_DIR,
        help=f"pasta do dataset em construção (padrão: {DEFAULT_DIR})",
    )
    return parser


def finish(issues: Sequence[str], next_step: str) -> int:
    """Mostra as pendências ou o próximo passo.

    Returns:
        Código de saída: 0 sem pendências, 1 com pendências.
    """
    if issues:
        print(f"\nPendências ({len(issues)}):")
        for issue in issues:
            print(f"  ✕ {issue}")
        print("\nResolva e rode este passo de novo.")
        return 1
    print(f"\n✓ Passo concluído. {next_step}")
    return 0


def run(main: Any) -> None:
    """Executa o `main` de um passo e troca o traceback de `LabError` pela mensagem."""
    try:
        sys.exit(main())
    except LabError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        sys.exit(2)
