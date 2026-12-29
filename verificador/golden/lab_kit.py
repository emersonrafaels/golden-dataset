"""Kit de scripts do Golden Lab: o rascunho do painel nos arquivos que os scripts leem.

Os scripts ficam em `scripts/golden_lab/` e não dependem deste pacote: dá para copiá-los
para outro projeto. Aqui o painel mostra o código de cada passo, executa os scripts com o
rascunho da pessoa numa pasta temporária e monta o zip do kit com os dados dela.

Só rodam os scripts do repositório, com argumentos fixos: o navegador nunca envia código.
"""

from __future__ import annotations

import csv
import io
import json
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from verificador.golden.genai import KIT_ROOT
from verificador.golden.lab import (
    LabDraft,
    LabTask,
    LabVote,
    audit_sample,
)

WORKSPACE = "meu_golden"
RUN_TIMEOUT_S = 60
# Depende deste repositório: fica fora do zip, que é para levar a outros projetos.
_REPO_ONLY = {"system_agent.py"}


class KitCommand(BaseModel):
    """Um comando do passo e o que ele faz."""

    model_config = ConfigDict(frozen=True)

    command: str
    purpose: str


class KitStep(BaseModel):
    """Um passo do kit: os comandos, os arquivos de código e o que o painel executa."""

    model_config = ConfigDict(frozen=True)

    step: int
    script: str
    summary: str
    commands: tuple[KitCommand, ...]
    related: tuple[str, ...] = ("genai_eval.py", "golden_io.py")


def _step(
    step: int, script: str, summary: str, *commands: tuple[str, str], related: Sequence[str] = ()
) -> KitStep:
    """Monta um passo; cada comando vem como (argumentos extras, finalidade)."""
    return KitStep(
        step=step,
        script=script,
        summary=summary,
        commands=tuple(
            KitCommand(command=f"python {script} --dir {WORKSPACE} {extra}".strip(), purpose=text)
            for extra, text in commands
        ),
        related=(*related, "genai_eval.py", "golden_io.py"),
    )


KIT_STEPS: tuple[KitStep, ...] = (
    _step(
        1,
        "step1_task.py",
        "Cria e confere o task.json: tipo de caso, pergunta, classes e critérios de aprovação.",
        ("--kind {kind}", "cria o modelo; rode de novo depois de preencher"),
        ("--kind {kind} --example", "ou começa pelo exemplo pronto, numa pasta vazia"),
    ),
    _step(
        2,
        "step2_sample.py",
        "Sorteia o núcleo a partir dos seus dados e junta os casos de desafio em cases.csv.",
        (
            "--input operacao.csv --id-col id --text-col texto --size 200",
            "sorteia o núcleo do seu CSV",
        ),
        ("", "confere o cases.csv que já existe"),
    ),
    _step(
        3,
        "step3_rubric.py",
        "Cria o rubric.md com uma seção por classe e confere se toda classe foi explicada.",
        ("", "cria o modelo; rode de novo depois de preencher"),
    ),
    _step(
        4,
        "step4_label.py",
        "Gera uma planilha por revisor, votes_a.csv e votes_b.csv, e confere o preenchimento.",
        ("", "gera as planilhas; rode de novo depois dos votos"),
    ),
    _step(
        5,
        "step5_adjudicate.py",
        "Calcula o Kappa, lista os conflitos em adjudication.csv e sorteia a auditoria em "
        "audit.csv.",
        ("", "rode de novo depois das decisões e depois da auditoria"),
    ),
    _step(
        6,
        "step6_freeze.py",
        "Separa os grupos em splits.csv, roda os seis controles e congela a versão com SHA-256.",
        ("--check", "propõe os conjuntos e audita, sem congelar"),
        ("", "congela, se os seis controles passarem"),
    ),
    _step(
        7,
        "step7_test.py",
        "Testa um sistema no holdout e decide: aprovar, bloquear ou coletar mais casos.",
        ("--system system_example.py", "testa o sistema de exemplo, sem LLM"),
        ("--system meu_sistema.py", "testa o seu: um arquivo com predict(case)"),
        ("--predictions respostas.csv", "ou só as respostas, geradas em qualquer linguagem"),
        ("--system meu_sistema.py --judge meu_juiz.py", "com um juiz, humano ou LLM"),
        related=("system_example.py",),
    ),
)


class KitFile(BaseModel):
    """Arquivo de texto do kit ou da pasta de trabalho."""

    model_config = ConfigDict(frozen=True)

    name: str
    content: str


class KitRun(BaseModel):
    """Resultado da execução de um passo."""

    model_config = ConfigDict(frozen=True)

    step: int
    commands: tuple[str, ...]
    exit_code: int  # 0 sem pendências, 1 com pendências, 2 erro de uso
    output: str
    files: tuple[KitFile, ...]  # criados ou alterados pelo passo


def workspace_files(draft: LabDraft) -> dict[str, str]:
    """Converte o rascunho nos arquivos da pasta de trabalho do kit.

    Args:
        draft: Rascunho do painel, completo ou não.

    Returns:
        Nome do arquivo -> conteúdo; vazio para um rascunho em branco.
    """
    task = draft.task
    if draft == LabDraft(task=LabTask(kind=task.kind)):
        return {}
    files = {
        "task.json": _json(
            {
                "kind": task.kind,
                "question": task.question,
                "unit_of_analysis": task.unit_of_analysis,
                "critical_error": task.critical_error,
                "owner": task.owner,
                "labels": task.labels,
                "negative_label": task.negative_label,
                "abstain_label": task.abstain_label,
                "critical_label": task.critical_label,
                "min_accuracy": task.min_accuracy,
                "max_critical_errors": task.max_critical_errors,
                "top_k": task.top_k,
            }
        ),
    }
    if draft.corpus:
        files["corpus.csv"] = _csv(("id", "text"), ((d.id, d.text) for d in draft.corpus))
    if task.rubric:
        # Os scripts conferem se a rubrica cita todas as classes pelo nome.
        listing = "\n".join(f"- {name}: {text}" for name, text in task.labels.items())
        files["rubric.md"] = f"# Rubrica\n\n{task.rubric}\n\n## Classes\n\n{listing}\n"
    if draft.cases:
        files |= _case_files(draft)
    return files


def _case_files(draft: LabDraft) -> dict[str, str]:
    """Planilhas dos casos; as de decisão, auditoria e conjuntos só se houver conteúdo."""
    cases = draft.cases

    def cells(vote: LabVote | None) -> tuple[str, str]:
        """Classe e referência de um voto, como células do CSV."""
        return (vote.label, vote.answer or "") if vote else ("", "")

    files = {
        "cases.csv": _csv(
            ("id", "text", "context", "suite", "group", "proposal"),
            ((c.id, c.text, c.context or "", c.suite.value, c.group_id, c.proposal) for c in cases),
        )
    }
    for index, name in enumerate("ab"):
        if any(c.votes[index] is not None or c.evidence for c in cases):
            files[f"votes_{name}.csv"] = _csv(
                ("id", "text", "context", "label", "answer", "evidence"),
                (
                    (c.id, c.text, c.context or "", *cells(c.votes[index]), c.evidence)
                    for c in cases
                ),
            )
    if decided := [c for c in cases if c.adjudication is not None]:
        files["adjudication.csv"] = _csv(
            (
                "id",
                "text",
                "label_a",
                "answer_a",
                "label_b",
                "answer_b",
                "label",
                "answer",
                "reason",
            ),
            (
                (
                    c.id,
                    c.text,
                    *cells(c.votes[0]),
                    *cells(c.votes[1]),
                    *cells(c.adjudication),
                    c.adjudication_reason,
                )
                for c in decided
            ),
        )
    sample = set(audit_sample(cases))
    if audited := [c for c in cases if c.id in sample and c.audit is not None]:
        files["audit.csv"] = _csv(
            ("id", "text", "context", "label", "answer", "evidence", "ok"),
            (
                (
                    c.id,
                    c.text,
                    c.context or "",
                    *cells(c.reference),
                    c.evidence,
                    "sim" if c.audit else "não",
                )
                for c in audited
            ),
        )
    if any(c.split is not None for c in cases):
        files["splits.csv"] = _csv(
            ("id", "text", "group", "split"),
            ((c.id, c.text, c.group_id, c.split or "") for c in cases),
        )
    return files


def _csv(header: Sequence[str], rows: Iterable[Sequence[str]]) -> str:
    """CSV no formato do kit (";"); o BOM entra ao gravar."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(header)
    writer.writerows(rows)
    return buffer.getvalue()


def _json(content: Any) -> str:
    """JSON legível, com quebra de linha no fim."""
    return json.dumps(content, ensure_ascii=False, indent=2) + "\n"


def encode_file(name: str, content: str) -> bytes:
    """Bytes do arquivo; os CSVs levam BOM, para o Excel reconhecer os acentos.

    Args:
        name: Nome do arquivo.
        content: Texto.

    Returns:
        Conteúdo codificado em UTF-8.
    """
    return content.encode("utf-8-sig" if name.endswith(".csv") else "utf-8")


class LabKit:
    """Lê, executa e empacota os scripts do Golden Lab."""

    def __init__(self, root: Path = KIT_ROOT) -> None:
        """Guarda a pasta dos scripts.

        Args:
            root: Pasta com os scripts, o README e o exemplo.
        """
        self._root = root

    def files(self) -> list[KitFile]:
        """Código dos scripts mostrados no painel, sem repetição."""
        names = dict.fromkeys(n for s in KIT_STEPS for n in (s.script, *s.related))
        return [
            KitFile(name=n, content=(self._root / n).read_text(encoding="utf-8")) for n in names
        ]

    def run(self, step: int, files: Mapping[str, str]) -> KitRun:
        """Executa um passo numa pasta temporária com os dados informados.

        O passo 7 congela antes uma versão descartável, porque o teste só roda contra uma
        versão, e avalia o sistema de exemplo.

        Args:
            step: Número do passo, de 1 a 7.
            files: Arquivos da pasta de trabalho (`workspace_files`).

        Returns:
            Saída, código de saída e arquivos criados ou alterados.

        Raises:
            KeyError: Se o passo não existir.
            RuntimeError: Se o script passar do tempo limite.
        """
        meta = next((s for s in KIT_STEPS if s.step == step), None)
        if meta is None:
            raise KeyError(f"o passo {step} não existe no kit")
        commands = [[meta.script, "--dir", WORKSPACE]]
        if step == 7:
            commands[0] += ["--system", "system_example.py"]
            commands.insert(0, ["step6_freeze.py", "--dir", WORKSPACE])

        with tempfile.TemporaryDirectory(prefix="golden-lab-") as temporary:
            workspace = Path(temporary) / WORKSPACE
            workspace.mkdir()
            for name, content in files.items():
                (workspace / name).write_bytes(encode_file(name, content))
            before = _snapshot(workspace)
            outputs, done, exit_code = [], [], 0
            for arguments in commands:
                exit_code, output = self._execute(arguments, Path(temporary))
                done.append(f"python {' '.join(arguments)}")
                outputs.append(f"$ {done[-1]}\n{output.strip()}")
                if exit_code:
                    break
            changed = [n for n, raw in _snapshot(workspace).items() if before.get(n) != raw]
            produced = tuple(
                KitFile(name=name, content=(workspace / name).read_text(encoding="utf-8-sig"))
                for name in sorted(changed)
            )
        return KitRun(
            step=step,
            commands=tuple(done),
            exit_code=exit_code,
            output="\n\n".join(outputs),
            files=produced,
        )

    def _execute(self, arguments: Sequence[str], folder: Path) -> tuple[int, str]:
        """Roda um script do kit com o Python do painel.

        Args:
            arguments: Nome do script e argumentos.
            folder: Pasta de onde o script é chamado.

        Returns:
            Código de saída e saída combinada.

        Raises:
            RuntimeError: Se passar do tempo limite.
        """
        script, *rest = arguments
        try:
            process = subprocess.run(
                [sys.executable, "-B", "-u", "-X", "utf8", str(self._root / script), *rest],
                cwd=folder,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                encoding="utf-8",
                errors="replace",
                timeout=RUN_TIMEOUT_S,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"{script} passou de {RUN_TIMEOUT_S} segundos") from exc
        return process.returncode, process.stdout

    def archive(self, files: Mapping[str, str]) -> bytes:
        """Empacota os scripts, o exemplo e os dados da pessoa.

        Args:
            files: Arquivos da pasta de trabalho; vazio leva só o kit.

        Returns:
            Conteúdo do zip, com tudo dentro de `golden_lab/`.
        """
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as package:
            for path in sorted([*self._root.glob("*.py"), *self._root.glob("*.md")]):
                if path.name not in _REPO_ONLY:
                    package.write(path, f"golden_lab/{path.name}")
            for path in sorted((self._root / "examples").glob("*/*")):
                package.write(path, f"golden_lab/{path.relative_to(self._root).as_posix()}")
            for name, content in files.items():
                package.writestr(f"golden_lab/{WORKSPACE}/{name}", encode_file(name, content))
        return buffer.getvalue()


def _snapshot(folder: Path) -> dict[str, bytes]:
    """Conteúdo de cada arquivo da pasta, por caminho relativo."""
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in folder.rglob("*")
        if path.is_file()
    }
