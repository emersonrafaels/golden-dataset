"""Versões congeladas do Golden Lab e o teste de um sistema contra elas.

Cada versão fica em `data/golden/lab/v<N>/`:

- `golden_set.json`: tarefa, casos, votos, adjudicações, base de apoio e controles, com o
  SHA-256 do conteúdo. Não muda depois de gravado; qualquer alteração vira nova versão.
- `labels.csv`: só a referência, para abrir no Excel ou usar em outro lugar.
- `ficha.md`: a ficha do dataset para quem vai usá-lo.
- `tests/`: um relatório por teste feito contra a versão.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import threading
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from verificador.golden.genai import KINDS, baseline, evaluate, normalize, percent, to_output
from verificador.golden.lab import (
    SPLIT_LABELS,
    SUITE_LABELS,
    LabAudit,
    LabCase,
    LabDocument,
    LabDraft,
    LabSplit,
    LabSuite,
    LabTask,
)

_VERSION = re.compile(r"v[1-9]\d*")
_YES, _NO = {"sim", "s", "ok", "1", "true"}, {"nao", "n", "0", "false"}


class LabNotReadyError(ValueError):
    """O rascunho não passou em todos os controles e não pode ser congelado."""


class LabIntegrityError(ValueError):
    """O conteúdo da versão congelada não bate com o hash gravado."""


class LabVersion(BaseModel):
    """Versão congelada, exatamente como gravada em `golden_set.json`."""

    model_config = ConfigDict(frozen=True)

    version: str
    frozen_at: datetime
    sha256: str
    task: LabTask
    cases: tuple[LabCase, ...]
    corpus: tuple[LabDocument, ...] = ()
    audit: LabAudit


class LabDecision(StrEnum):
    """Decisão do teste: aprovar, bloquear ou coletar mais casos."""

    APPROVED = "APPROVED"
    BLOCKED = "BLOCKED"
    COLLECT_MORE = "COLLECT_MORE"


class LabTableRow(BaseModel):
    """Precisão, recall e F1 de uma classe, um rótulo ou um tipo de entidade."""

    model_config = ConfigDict(frozen=True)

    name: str
    support: int
    precision: float | None
    recall: float | None
    f1: float | None


class LabUsage(BaseModel):
    """Consumo de um teste com LLM."""

    model_config = ConfigDict(frozen=True)

    calls: int = 0
    cached: int = 0  # respostas do cache em disco, sem custo
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: float | None = None  # média das chamadas feitas
    cost_usd: float | None = None  # None: algum modelo sem preço configurado


class LabSuiteResult(BaseModel):
    """Resultado de um recorte: acerto, intervalo de Wilson de ~95% e medidas do tipo."""

    model_config = ConfigDict(frozen=True)

    n: int
    passed: int
    accuracy: float | None
    low: float | None
    high: float | None
    metrics: dict[str, float]
    table: tuple[LabTableRow, ...] = ()


class LabAnswer(BaseModel):
    """Classe e conteúdo: da referência ou da resposta do sistema."""

    model_config = ConfigDict(frozen=True)

    label: str
    answer: str
    sources: str = ""


class LabTestItem(BaseModel):
    """Conferência de um caso."""

    model_config = ConfigDict(frozen=True)

    id: str
    text: str
    context: str = ""
    suite: LabSuite
    expected: LabAnswer
    predicted: LabAnswer
    ok: bool | None  # None: caso de abstenção, fora da nota
    critical: bool
    metrics: dict[str, float]
    notes: tuple[str, ...]
    detail: str


class LabTestReport(BaseModel):
    """Teste de um sistema contra um conjunto de uma versão congelada."""

    model_config = ConfigDict(frozen=True)

    test_id: str
    version: str
    split: LabSplit
    method: str  # "baseline" (sem LLM), "agent" (agente do painel) ou "upload" (respostas)
    system: str
    agent: dict[str, Any] | None = None  # o agente como estava no teste
    judge_model: str | None = None  # LLM que julgou o conteúdo, se houve
    executed_at: datetime
    decision: LabDecision | None  # None em desenvolvimento: só o holdout decide
    reasons: tuple[str, ...]
    cases_needed: int | None
    suites: dict[LabSuite, LabSuiteResult]
    critical_errors: int
    technical_errors: int
    abstained_total: int
    abstained_accepted: int
    usage: LabUsage | None = None
    items: tuple[LabTestItem, ...]


def _content_hash(task: LabTask, cases: Sequence[LabCase], corpus: Sequence[LabDocument]) -> str:
    """SHA-256 do conteúdo que define a versão.

    Args:
        task: Contrato da avaliação.
        cases: Casos com votos e adjudicações.
        corpus: Base de apoio.

    Returns:
        Hash hexadecimal.
    """
    content = {
        "task": task.model_dump(mode="json"),
        # As chaves são ordenadas abaixo; nos níveis, a ordem das classes é a própria escala.
        "label_order": list(task.labels),
        "cases": [c.model_dump(mode="json") for c in cases],
        "corpus": [d.model_dump(mode="json") for d in corpus],
    }
    raw = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class LabVersionStore:
    """Congela e lê as versões do lab e guarda os testes de cada uma."""

    def __init__(self, root: Path) -> None:
        """Guarda a pasta das versões (criada no primeiro congelamento).

        Args:
            root: Normalmente `data/golden/lab`.
        """
        self._root = root
        self._lock = threading.Lock()

    @property
    def root(self) -> Path:
        """Pasta das versões."""
        return self._root

    def names(self) -> list[str]:
        """Versões congeladas, da mais recente para a mais antiga."""
        if not self._root.exists():
            return []
        found = [
            p.name
            for p in self._root.iterdir()
            if _VERSION.fullmatch(p.name) and (p / "golden_set.json").exists()
        ]
        return sorted(found, key=lambda name: int(name[1:]), reverse=True)

    def load(self, version: str) -> LabVersion:
        """Lê uma versão e confere o hash.

        Args:
            version: Nome da versão ("v1", "v2"...).

        Returns:
            Versão congelada.

        Raises:
            KeyError: Se a versão não existir.
            LabIntegrityError: Se o arquivo mudou depois do congelamento.
        """
        path = self._folder(version) / "golden_set.json"
        if not path.exists():
            raise KeyError(f"versão {version} não existe no Golden Lab")
        frozen = LabVersion.model_validate_json(path.read_text(encoding="utf-8"))
        digest = _content_hash(frozen.task, frozen.cases, frozen.corpus)
        if digest != frozen.sha256:
            raise LabIntegrityError(
                f"a versão {version} foi alterada depois de congelada (o hash não confere); "
                "descarte-a e congele uma nova"
            )
        return frozen

    def freeze(self, draft: LabDraft, audit: LabAudit) -> LabVersion:
        """Grava o rascunho aprovado como uma versão nova e imutável.

        Args:
            draft: Rascunho auditado.
            audit: Resultado da auditoria do mesmo rascunho.

        Returns:
            Versão gravada.

        Raises:
            LabNotReadyError: Se algum controle falhou.
        """
        if not audit.ready:
            failed = ", ".join(c.name for c in audit.controls if not c.ok)
            raise LabNotReadyError(f"o gate de dados bloqueou o congelamento: {failed}")
        with self._lock:
            taken = [int(p.name[1:]) for p in self._existing_folders()]
            version = f"v{max(taken, default=0) + 1}"
            frozen = LabVersion(
                version=version,
                frozen_at=datetime.now(UTC),
                sha256=_content_hash(draft.task, draft.cases, draft.corpus),
                task=draft.task,
                cases=draft.cases,
                corpus=draft.corpus,
                audit=audit,
            )
            folder = self._root / version
            folder.mkdir(parents=True)
            self._write_labels(folder / "labels.csv", frozen)
            (folder / "ficha.md").write_text(dataset_card(frozen), encoding="utf-8")
            # Por último: sem ele a pasta não conta como versão.
            (folder / "golden_set.json").write_text(
                frozen.model_dump_json(indent=2), encoding="utf-8"
            )
        return frozen

    @staticmethod
    def _write_labels(path: Path, frozen: LabVersion) -> None:
        """Grava só a referência, para abrir no Excel ou usar em outro lugar.

        Args:
            path: Arquivo a criar.
            frozen: Versão sendo congelada.
        """
        header = ("id", "text", "context", "suite", "split", "label", "answer")
        rows = [
            (c.id, c.text, c.context, c.suite, c.split, vote.label, vote.answer)
            for c in frozen.cases
            if (vote := c.reference) is not None
        ]
        path.write_bytes(write_table(header, rows))

    def save_test(self, report: LabTestReport) -> None:
        """Guarda o relatório de um teste na pasta da versão.

        Args:
            report: Relatório do teste.
        """
        folder = self._folder(report.version) / "tests"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = report.executed_at.strftime("%Y%m%d-%H%M%S")
        (folder / f"{stamp}_{report.test_id[:8]}.json").write_text(
            report.model_dump_json(indent=2), encoding="utf-8"
        )

    def tests(self, version: str) -> list[LabTestReport]:
        """Testes feitos contra uma versão, do mais recente para o mais antigo.

        Args:
            version: Nome da versão.

        Returns:
            Relatórios gravados.
        """
        reports = [
            LabTestReport.model_validate_json(p.read_text(encoding="utf-8"))
            for p in (self._folder(version) / "tests").glob("*.json")
        ]
        return sorted(reports, key=lambda r: r.executed_at, reverse=True)

    def _existing_folders(self) -> list[Path]:
        """Pastas com nome de versão, inclusive as de um congelamento interrompido."""
        if not self._root.exists():
            return []
        return [p for p in self._root.iterdir() if _VERSION.fullmatch(p.name)]

    def _folder(self, version: str) -> Path:
        """Pasta da versão; só aceita nomes "v<N>" (o valor vem da URL).

        Args:
            version: Nome da versão.

        Returns:
            Caminho da pasta.

        Raises:
            KeyError: Se o nome não for de uma versão.
        """
        if not _VERSION.fullmatch(version):
            raise KeyError(f"versão {version!r} não existe no Golden Lab")
        return self._root / version


def write_table(header: Sequence[str], rows: Sequence[Sequence[Any]]) -> bytes:
    """CSV com ";" e BOM, que o Excel em português abre com dois cliques.

    Args:
        header: Colunas.
        rows: Linhas; None vira célula vazia.

    Returns:
        Conteúdo codificado.
    """
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(header)
    writer.writerows([["" if v is None else str(v) for v in row] for row in rows])
    return buffer.getvalue().encode("utf-8-sig")


def dataset_card(frozen: LabVersion) -> str:
    """Ficha do dataset em Markdown: propósito, composição, qualidade e limites.

    Args:
        frozen: Versão congelada.

    Returns:
        Texto da ficha.
    """
    task, cases = frozen.task, frozen.cases
    kind = KINDS[task.kind]
    references = Counter(c.reference.label for c in cases if c.reference)
    splits = Counter(c.split.value for c in cases if c.split)
    suites = Counter(c.suite.value for c in cases)

    def listing(counts: Mapping[str, int], names: Mapping[str, str]) -> str:
        return "\n".join(f"- {label}: {counts.get(key, 0)}" for key, label in names.items())

    controls = "\n".join(f"- {c.name}: {c.observed} ({c.rule})" for c in frozen.audit.controls)
    support = ""
    if frozen.corpus:
        listed = "\n".join(f"- {d.id}" for d in frozen.corpus)
        support = f"\n## {kind.corpus_name} ({len(frozen.corpus)})\n\n{listed}\n"
    adjudicated = sum(c.adjudication is not None for c in cases)
    limits = ["- Concordância entre revisores não prova que o rótulo está correto."]
    if synthetic := sum(c.synthetic for c in cases):
        limits.append(
            f"- {synthetic} de {len(cases)} casos usam votos do exemplo didático: não servem "
            "para aprovar uma mudança real."
        )
    return f"""# Golden Dataset {frozen.version}

{task.question}

- Tipo de caso: {kind.name}
- Responsável: {task.owner}
- Congelado em: {frozen.frozen_at.isoformat(timespec="seconds")}
- SHA-256 do conteúdo: `{frozen.sha256}`
- Unidade de análise: {task.unit_of_analysis}
- Erro impeditivo: {task.critical_error}
- Critérios definidos antes do teste: acerto mínimo de {percent(task.min_accuracy)} no núcleo
  representativo e no máximo {task.max_critical_errors} erros impeditivos
- Acerto: {kind.pass_rule}
- O que conta como erro impeditivo: {kind.critical_rule}

## Rubrica

{task.rubric}

## Composição ({len(cases)} casos)

{listing(references, {name: name for name in task.labels})}

Por conjunto:

{listing(splits, SPLIT_LABELS)}

Por recorte:

{listing(suites, SUITE_LABELS)}

Casos adjudicados: {adjudicated}

## Controles do gate de dados

{controls}
{support}
## Limites

{chr(10).join(limits)}
- O holdout não calibra, não vira exemplo e não altera prompt.
- Qualquer correção gera uma nova versão.
"""


class LabTester:
    """Confere o resultado de um sistema com a referência de uma versão congelada."""

    @staticmethod
    def cases_of(frozen: LabVersion, split: LabSplit) -> list[LabCase]:
        """Casos de um conjunto que pode ser testado.

        Args:
            frozen: Versão congelada.
            split: Conjunto pedido.

        Returns:
            Casos do conjunto.

        Raises:
            ValueError: Para a memória (são exemplos, não teste) ou conjunto vazio.
        """
        if split is LabSplit.MEMORY:
            raise ValueError("a memória guarda exemplos consultáveis; teste em dev ou no holdout")
        cases = [c for c in frozen.cases if c.split is split]
        if not cases:
            raise ValueError(f"a versão {frozen.version} não tem casos em {split.value}")
        return cases

    @staticmethod
    def baseline(frozen: LabVersion, split: LabSplit) -> dict[str, Any]:
        """Respostas da linha de base sem LLM, com a base de apoio e a memória da versão.

        Args:
            frozen: Versão congelada.
            split: Conjunto a responder.

        Returns:
            Resposta por ID.

        Raises:
            ValueError: Se a versão não tiver documentos ou exemplos para consultar.
        """
        spec = frozen.task.spec()
        memory = [
            (c.text, c.reference.label, c.reference.answer or "")
            for c in frozen.cases
            if c.split is LabSplit.MEMORY
            and c.reference
            and c.reference.label in spec.scored_labels
        ]
        predict = baseline(spec, {d.id: d.text for d in frozen.corpus}, memory)
        return {
            c.id: predict({"text": c.text, "context": c.context or ""})
            for c in LabTester.cases_of(frozen, split)
        }

    def read_answers(self, frozen: LabVersion, split: LabSplit, text: str) -> dict[str, Any]:
        """Lê as respostas de um sistema externo, uma linha por caso.

        Args:
            frozen: Versão congelada.
            split: Conjunto respondido.
            text: CSV com `id` e `label`, `answer`, `sources` ou `verdict`.

        Returns:
            Resposta por ID.

        Raises:
            ValueError: Se faltar coluna ou caso, ou se houver valor inválido.
        """
        header = text.lstrip("\ufeff").split("\n", 1)[0]
        delimiter = ";" if header.count(";") > header.count(",") else ","
        reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff"), newline=""), delimiter=delimiter)
        rows = [{(k or "").strip().lower(): (v or "") for k, v in r.items() if k} for r in reader]
        columns = {name.strip().lower() for name in reader.fieldnames or ()}
        if "id" not in columns or not columns & {"label", "answer"}:
            raise ValueError("o CSV precisa da coluna id e de label ou answer")
        expected = {c.id for c in self.cases_of(frozen, split)}
        ids = Counter(row["id"].strip() for row in rows)
        problems = {
            "faltam": sorted(expected - set(ids)),
            "sobram": sorted(set(ids) - expected),
            "repetidos": sorted(i for i, n in ids.items() if n > 1),
        }
        if found := "; ".join(f"{k}: {', '.join(v[:10])}" for k, v in problems.items() if v):
            raise ValueError(f"o CSV precisa de uma linha por caso do conjunto ({found})")
        spec = frozen.task.spec()
        outputs = {}
        for row in rows:
            case_id, label = row["id"].strip(), row.get("label", "").strip()
            verdict = normalize(row.get("verdict", ""))
            if verdict and verdict not in _YES | _NO:
                raise ValueError(f"{case_id}: verdict precisa ser sim, não ou vazio")
            try:
                outputs[case_id] = to_output(
                    spec,
                    {
                        "label": label,
                        "answer": row.get("answer", ""),
                        "sources": row.get("sources", ""),
                        "verdict": verdict in _YES if verdict else None,
                    },
                )
            except ValueError as exc:
                raise ValueError(f"{case_id}: {exc}") from exc
        return outputs

    def report(
        self,
        frozen: LabVersion,
        split: LabSplit,
        outputs: Mapping[str, Any],
        *,
        test_id: str,
        method: str,
        system: str,
        agent: dict[str, Any] | None = None,
        judge_model: str | None = None,
        usage: LabUsage | None = None,
    ) -> LabTestReport:
        """Avalia as respostas por recorte e aplica os critérios definidos na tarefa.

        Args:
            frozen: Versão congelada.
            split: Conjunto testado.
            outputs: Resposta do sistema por ID, uma para cada caso do conjunto.
            test_id: Identificador do teste.
            method: "baseline", "agent" ou "upload".
            system: Descrição do sistema testado (modelo ou regras).
            agent: Configuração do agente testado.
            judge_model: LLM que julgou o conteúdo.
            usage: Chamadas, tokens e custo, quando houve LLM.

        Returns:
            Relatório, com a decisão quando o conjunto é o holdout.

        Raises:
            ValueError: Se o resultado não cobrir exatamente os casos do conjunto.
        """
        cases = self.cases_of(frozen, split)
        if set(outputs) != {c.id for c in cases}:
            raise ValueError("o resultado não corresponde aos casos do conjunto testado")
        references = [(c, c.reference) for c in cases]
        result = evaluate(
            frozen.task.spec(),
            [
                {
                    "id": case.id,
                    "text": case.text,
                    "context": case.context or "",
                    "suite": case.suite.value,
                    "reference": {"label": vote.label, "answer": vote.answer or ""},
                }
                for case, vote in references
                if vote is not None  # sempre verdade: o gate exige referência
            ],
            outputs,
        )
        if split is not LabSplit.HOLDOUT:
            result["decision"] = None
        return LabTestReport(
            test_id=test_id,
            version=frozen.version,
            split=split,
            method=method,
            system=system,
            executed_at=datetime.now(UTC),
            agent=agent,
            judge_model=judge_model,
            usage=usage,
            **result,
        )
