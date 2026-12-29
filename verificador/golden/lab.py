"""Golden Lab: construção guiada de um Golden Dataset, da tarefa ao congelamento.

Serve a qualquer tarefa de IA generativa: classificação, multirrótulo, níveis, comparação,
entidades, busca, RAG, chatbot, resumo, geração, campos e ferramentas. O tipo define as
classes, a forma da referência e a regra de avaliação, que vêm do kit
(`verificador/golden/genai.py`).

Segue as sete decisões do material oficial (`docs/guia/golden_lab.html`): tarefa,
amostra, rubrica, rótulos independentes, adjudicação, separação e congelamento, e
avaliação. Este módulo guarda os contratos do rascunho e o auditor, que mede a saúde do
conjunto (não a do modelo) em seis controles. Só um rascunho que passa em todos vira
versão (`verificador/golden/lab_store.py`).
"""

from __future__ import annotations

import hashlib
import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from verificador.golden.genai import (
    KINDS,
    Spec,
    answer_issues,
    answer_key,
    answer_overlap,
    leak_key,
    normalize,
)

# Limites dos controles, os mesmos do gate de dados do material oficial.
MIN_KAPPA = 0.80
MIN_AUDIT_APPROVAL = 0.95
AUDIT_FRACTION = 0.20
MIN_AUDIT_SAMPLE = 3


class LabSplit(StrEnum):
    """Destino de um grupo de casos."""

    DEV = "dev"
    MEMORY = "memory"
    HOLDOUT = "holdout"


class LabSuite(StrEnum):
    """Recorte da amostra; os resultados de cada um nunca são somados."""

    CORE = "core"  # núcleo representativo da operação
    CHALLENGE = "challenge"  # casos de fronteira, raros e negativos difíceis


SPLIT_LABELS = {"dev": "Desenvolvimento", "memory": "Memória", "holdout": "Holdout"}
SUITE_LABELS = {"core": "Núcleo representativo", "challenge": "Suíte de desafio"}


class _LabModel(BaseModel):
    """Base imutável dos contratos do lab."""

    model_config = ConfigDict(frozen=True, str_strip_whitespace=True)


class LabVote(_LabModel):
    """Julgamento de um revisor: a classe e, quando ela pede, a referência.

    A forma da referência depende do tipo de caso: rótulos, entidades, documentos, fatos
    exigidos, campos ou ferramentas (ver `scripts/golden_lab/genai_eval.py`).
    """

    label: str = Field(min_length=1)
    answer: str | None = None

    def same_as(self, other: LabVote) -> bool:
        """Compara classe e referência (sem diferenciar caixa, acentos e ordem dos itens).

        Args:
            other: Outro voto.

        Returns:
            True se os dois votos apontam a mesma referência.
        """
        return self.label == other.label and answer_key(self.answer or "") == answer_key(
            other.answer or ""
        )


class LabTask(_LabModel):
    """Contrato da avaliação, definido antes de olhar qualquer resultado."""

    kind: str = Field(default="classification", description="tipo de caso")
    question: str = Field(default="", description="pergunta avaliável que a base responde")
    unit_of_analysis: str = Field(default="", description="o que é um caso")
    critical_error: str = Field(default="", description="erro que não pode passar")
    rubric: str = Field(default="", description="regras de decisão e de abstenção")
    owner: str = Field(default="", description="responsável pela versão")
    labels: dict[str, str] = Field(
        default_factory=dict,
        description="classe -> descrição; vazio usa as do tipo; nos níveis, a ordem é a escala",
    )
    negative_label: str | None = Field(default=None, description="classe que recusa")
    abstain_label: str | None = Field(default=None, description="classe fora da nota")
    critical_label: str | None = Field(default=None, description="classe que não se pode perder")
    min_accuracy: float = Field(default=0.8, gt=0, lt=1)
    max_critical_errors: int = Field(default=0, ge=0)
    top_k: int = Field(default=5, ge=1, le=100, description="posições avaliadas na busca")

    @model_validator(mode="after")
    def _check_labels(self) -> Self:
        """Completa as classes pelo tipo e confere os papéis de cada uma.

        Returns:
            A própria tarefa.

        Raises:
            ValueError: Se o tipo não existir ou um papel apontar para classe inexistente.
        """
        if self.kind not in KINDS:
            raise ValueError(f"tipo de caso desconhecido: {self.kind}")
        roles = ("negative_label", "abstain_label", "critical_label")
        if not self.labels:
            kind = KINDS[self.kind]
            object.__setattr__(self, "labels", dict(kind.labels))
            for role in roles:
                object.__setattr__(self, role, getattr(kind, role))
        for role in roles:
            value = getattr(self, role)
            if value is not None and value not in self.labels:
                raise ValueError(f"a classe “{value}” não está na tarefa")
        return self

    def spec(self) -> Spec:
        """Regras de avaliação da tarefa.

        Returns:
            Classes, papéis e critérios, no formato do avaliador.
        """
        return Spec(
            kind=self.kind,
            labels=dict(self.labels),
            negative_label=self.negative_label,
            abstain_label=self.abstain_label,
            critical_label=self.critical_label,
            min_accuracy=self.min_accuracy,
            max_critical_errors=self.max_critical_errors,
            top_k=self.top_k,
        )


class LabDocument(_LabModel):
    """Item da base de apoio: documento, ferramenta, rótulo ou tipo de entidade."""

    id: str = Field(min_length=1)
    text: str = ""


class LabCase(_LabModel):
    """Um caso do rascunho; pode estar incompleto enquanto a pessoa constrói a base."""

    id: str = Field(min_length=1)
    text: str = Field(default="", description="entrada do sistema: texto, pergunta, pedido...")
    context: str | None = Field(default=None, description="histórico, segundo texto, filtros...")
    proposal: str = Field(default="", description="referência sugerida por quem criou o caso")
    suite: LabSuite = LabSuite.CORE
    group_id: str = ""
    split: LabSplit | None = None
    evidence: str = ""
    votes: tuple[LabVote | None, LabVote | None] = (None, None)
    adjudication: LabVote | None = None
    adjudication_reason: str = ""
    audit: bool | None = Field(default=None, description="parecer do auditor, se sorteado")
    synthetic: bool = Field(default=False, description="votos do exemplo didático")

    @property
    def in_conflict(self) -> bool:
        """Os dois revisores votaram e discordaram (na classe ou na referência)."""
        first, second = self.votes
        return first is not None and second is not None and not first.same_as(second)

    @property
    def reference(self) -> LabVote | None:
        """Referência final: a adjudicação ou o consenso; None enquanto não houver."""
        if self.adjudication is not None:
            return self.adjudication
        first, second = self.votes
        return first if first is not None and second is not None and not self.in_conflict else None


class LabDraft(_LabModel):
    """Rascunho completo: a tarefa e os casos."""

    task: LabTask = LabTask()
    cases: tuple[LabCase, ...] = ()
    corpus: tuple[LabDocument, ...] = Field(
        default=(), description="documentos, ferramentas, rótulos ou tipos de entidade"
    )


class LabIssue(_LabModel):
    """Pendência encontrada pelo auditor, com o passo em que se resolve."""

    control: str
    step: int = Field(ge=1, le=6)
    message: str
    case_id: str | None = None


class LabControl(_LabModel):
    """Resultado de um dos seis controles do gate de dados."""

    id: str
    name: str
    rule: str
    observed: str
    ok: bool


class LabAgreement(_LabModel):
    """Concordância entre os dois revisores, antes da adjudicação."""

    n: int
    observed: float | None
    expected: float | None
    kappa: float | None
    items: float | None = Field(
        default=None, description="F1 médio dos itens da referência, com a mesma classe"
    )


class LabAudit(_LabModel):
    """Saúde do rascunho: controles, pendências, concordância e amostra de auditoria."""

    ready: bool
    controls: tuple[LabControl, ...]
    issues: tuple[LabIssue, ...]
    agreement: LabAgreement
    audit_sample: tuple[str, ...]
    conflicts: tuple[str, ...] = Field(default=(), description="casos com votos diferentes")


def cohen_kappa(pairs: Sequence[tuple[str, str]]) -> LabAgreement:
    """Kappa de Cohen (nominal) entre dois revisores nos mesmos itens.

    Args:
        pairs: Classe do revisor A e classe do revisor B, por item.

    Returns:
        Acordo observado, esperado e Kappa. O Kappa é None sem itens ou quando uma
        única classe domina os dois revisores (o acordo esperado é 1).
    """
    n = len(pairs)
    if n == 0:
        return LabAgreement(n=0, observed=None, expected=None, kappa=None)
    observed = sum(a == b for a, b in pairs) / n
    first, second = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    expected = sum(first[c] * second[c] for c in first) / n**2
    kappa = None if math.isclose(expected, 1.0) else (observed - expected) / (1 - expected)
    return LabAgreement(n=n, observed=observed, expected=expected, kappa=kappa)


def audit_sample(cases: Iterable[LabCase]) -> tuple[str, ...]:
    """Sorteia os casos da auditoria independente, de forma reproduzível.

    A ordem vem do hash do ID: quem monta a base não escolhe o que será auditado, e o
    mesmo conjunto dá sempre a mesma amostra.

    Args:
        cases: Casos do rascunho.

    Returns:
        IDs sorteados (20% da base, no mínimo 3), em ordem alfabética.
    """
    ids = sorted({c.id for c in cases}, key=lambda i: hashlib.sha256(i.encode("utf-8")).hexdigest())
    size = max(MIN_AUDIT_SAMPLE, math.ceil(len(ids) * AUDIT_FRACTION))
    return tuple(sorted(ids[:size]))


def _pct(value: float) -> str:
    """Fração como porcentagem inteira em pt-BR."""
    return f"{value * 100:.0f}%"


def count_of(n: int, singular: str, plural: str) -> str:
    """Quantidade com o substantivo concordando ("1 grupo", "2 grupos")."""
    return f"{n} {singular if n == 1 else plural}"


def _decimal(value: float) -> str:
    """Número com duas casas e vírgula decimal."""
    return f"{value:.2f}".replace(".", ",")


class LabAuditor:
    """Confere um rascunho nos seis controles do gate de dados.

    Mede a saúde do conjunto, não o desempenho do modelo. Passar no gate não prova que
    os rótulos estão certos: revisores podem concordar e estar errados.
    """

    def audit(self, draft: LabDraft) -> LabAudit:
        """Roda todos os controles.

        Args:
            draft: Rascunho, completo ou não.

        Returns:
            Controles, pendências (cada uma com o passo em que se resolve),
            concordância e amostra a auditar.
        """
        spec = draft.task.spec()
        sample = audit_sample(draft.cases)
        pairs = [(a, b) for a, b in (c.votes for c in draft.cases) if a and b]
        agreement = cohen_kappa([(a.label, b.label) for a, b in pairs])
        if spec.scorer not in ("exact", "scale"):
            found = [
                overlap
                for a, b in pairs
                if a.label == b.label
                and (overlap := answer_overlap(a.answer or "", b.answer or "")) is not None
            ]
            agreement = agreement.model_copy(
                update={"items": sum(found) / len(found) if found else None}
            )
        results = [
            self._completeness(draft, spec),
            self._coverage(draft.cases, spec),
            self._leakage(draft.cases),
            self._agreement(agreement),
            self._independent_audit(draft.cases, sample),
            self._pending(draft.cases),
        ]
        return LabAudit(
            ready=all(control.ok for control, _ in results),
            controls=tuple(control for control, _ in results),
            issues=tuple(issue for _, issues in results for issue in issues),
            agreement=agreement,
            audit_sample=sample,
            conflicts=tuple(c.id for c in draft.cases if c.in_conflict),
        )

    # -- Controles -----------------------------------------------------------------------

    def _completeness(self, draft: LabDraft, spec: Spec) -> tuple[LabControl, list[LabIssue]]:
        """Contrato preenchido e casos com texto, evidência e referência válida."""
        control = "completeness"
        issues = [
            LabIssue(control=control, step=step, message=message)
            for step, value, message in (
                (1, draft.task.question, "Escreva a pergunta que a base precisa responder."),
                (1, draft.task.unit_of_analysis, "Defina o que é um caso (unidade de análise)."),
                (1, draft.task.critical_error, "Diga qual erro não pode passar."),
                (1, draft.task.owner, "Informe quem responde por esta versão."),
                (3, draft.task.rubric, "Escreva a rubrica."),
            )
            if not value
        ]
        if len(spec.scored_labels) < 2 or not spec.positive_labels:
            message = "Defina ao menos duas classes que entram na nota."
            issues.append(LabIssue(control=control, step=1, message=message))
        if not draft.cases:
            issues.append(LabIssue(control=control, step=2, message="Inclua casos na amostra."))
        corpus = [document.id for document in draft.corpus]
        issues += [
            LabIssue(control=control, step=2, message=f"“{name}” está repetido na base de apoio.")
            for name, n in Counter(corpus).items()
            if n > 1
        ]
        repeated = {i for i, n in Counter(c.id for c in draft.cases).items() if n > 1}
        incomplete = set(repeated)
        for item_id in sorted(repeated):
            issues.append(
                LabIssue(control=control, step=2, case_id=item_id, message="ID repetido.")
            )
        for case in draft.cases:
            found = self._case_issues(case, spec, corpus)
            if found:
                incomplete.add(case.id)
            issues += [
                LabIssue(control=control, step=step, case_id=case.id, message=message)
                for step, message in found
            ]
        total = len(draft.cases)
        contract = "" if all(i.case_id for i in issues) else " • contrato incompleto"
        return (
            LabControl(
                id=control,
                name="Completude e validade",
                rule="Tarefa e rubrica escritas; todo caso com texto, evidência e referência "
                "que dá para avaliar",
                observed=f"{total - len(incomplete)} de {total} casos completos{contract}",
                ok=not issues,
            ),
            issues,
        )

    @staticmethod
    def _case_issues(case: LabCase, spec: Spec, corpus: Sequence[str]) -> list[tuple[int, str]]:
        """Pendências de preenchimento de um caso, com o passo de cada uma."""
        found: list[tuple[int, str]] = []
        if not case.text:
            found.append((2, "Falta o texto do caso."))
        kind = KINDS[spec.kind]
        if kind.context_required and not case.context:
            found.append((2, f"Falta “{kind.context_name}”."))
        if not case.evidence:
            found.append((4, "Registre a evidência que sustenta o rótulo."))
        for step, vote in [*((4, v) for v in case.votes), (5, case.adjudication)]:
            if vote is None:
                continue
            answer = vote.answer or ""
            issues = answer_issues(spec, vote.label, answer, corpus)
            found += [(step, issue[:1].upper() + issue[1:]) for issue in issues]
        return list(dict.fromkeys(found))

    @staticmethod
    def _coverage(cases: Sequence[LabCase], spec: Spec) -> tuple[LabControl, list[LabIssue]]:
        """As classes pontuáveis e os dois recortes no holdout."""
        control = "coverage"

        def classes(group: Iterable[LabCase]) -> set[str]:
            return {c.reference.label for c in group if c.reference is not None}

        holdout = [c for c in cases if c.split is LabSplit.HOLDOUT]
        scored = [c for c in holdout if c.reference and c.reference.label in spec.scored_labels]
        everywhere, reserved = classes(cases), classes(holdout)
        issues = []
        for label in spec.scored_labels:
            if label in reserved:
                continue
            missing_everywhere = label not in everywhere
            where = "na amostra" if missing_everywhere else "no holdout"
            issues.append(
                LabIssue(
                    control=control,
                    step=2 if missing_everywhere else 6,
                    message=f"Nenhum caso “{label}” {where}.",
                )
            )
        suites = {c.suite for c in scored}
        for suite in LabSuite:
            if suite not in suites:
                in_sample = any(c.suite is suite for c in cases)
                issues.append(
                    LabIssue(
                        control=control,
                        step=6 if in_sample else 2,
                        message=f"{SUITE_LABELS[suite.value]}: sem casos pontuáveis no holdout.",
                    )
                )
        covered, total = len(reserved & set(spec.scored_labels)), len(spec.scored_labels)
        return (
            LabControl(
                id=control,
                name="Cobertura dos estratos críticos",
                rule=f"As {total} classes e os 2 recortes presentes no holdout",
                observed=f"{covered} de {total} classes • {len(suites)} de 2 recortes",
                ok=not issues,
            ),
            issues,
        )

    @staticmethod
    def _leakage(cases: Sequence[LabCase]) -> tuple[LabControl, list[LabIssue]]:
        """Grupos inteiros num só conjunto e nenhum texto repetido entre conjuntos."""
        control = "leakage"
        issues: list[LabIssue] = []
        groups: dict[str, set[LabSplit]] = defaultdict(set)
        texts: dict[str, set[LabSplit]] = defaultdict(set)
        for case in cases:
            if not case.group_id:
                issues.append(
                    LabIssue(control=control, step=6, case_id=case.id, message="Defina o grupo.")
                )
            if case.split is None:
                issues.append(
                    LabIssue(
                        control=control,
                        step=6,
                        case_id=case.id,
                        message="Escolha o conjunto do caso.",
                    )
                )
                continue
            if case.group_id:
                groups[normalize(case.group_id)].add(case.split)
            texts[leak_key(case.text, case.context or "")].add(case.split)

        def where(splits: set[LabSplit]) -> str:
            return " × ".join(SPLIT_LABELS[s.value] for s in LabSplit if s in splits)

        shared = {g: s for g, s in groups.items() if len(s) > 1}
        repeated = {t: s for t, s in texts.items() if t and len(s) > 1}
        issues += [
            LabIssue(control=control, step=6, message=f"O grupo “{group}” está em {where(splits)}.")
            for group, splits in sorted(shared.items())
        ]
        issues += [
            LabIssue(
                control=control,
                step=6,
                message=f"O texto “{text}” se repete em {where(splits)}.",
            )
            for text, splits in sorted(repeated.items())
        ]
        unassigned = sum(c.split is None or not c.group_id for c in cases)
        observed = (
            f"{count_of(len(shared), 'grupo', 'grupos')} em comum • "
            f"{count_of(len(repeated), 'texto repetido', 'textos repetidos')}"
        )
        return (
            LabControl(
                id=control,
                name="Vazamento entre conjuntos",
                rule="Todo caso com grupo e conjunto; nenhum grupo nem texto em dois conjuntos",
                observed=observed
                + (f" • {count_of(unassigned, 'caso', 'casos')} sem destino" if unassigned else ""),
                ok=bool(cases) and not issues,
            ),
            issues,
        )

    @staticmethod
    def _agreement(agreement: LabAgreement) -> tuple[LabControl, list[LabIssue]]:
        """Kappa mínimo entre os revisores, antes da adjudicação."""
        control = "agreement"
        kappa = agreement.kappa
        ok = kappa is not None and kappa >= MIN_KAPPA
        if kappa is not None:
            observed = f"κ = {_decimal(kappa)} em {agreement.n} casos"
            message = (
                f"κ = {_decimal(kappa)}, abaixo de {_decimal(MIN_KAPPA)}: revise a rubrica com "
                "os revisores e rotule de novo. Não remova os casos difíceis."
            )
        elif agreement.n:
            observed = f"indefinido em {agreement.n} casos"
            message = "Kappa indefinido: todos os votos caem numa única classe."
        else:
            observed = "sem casos com dois votos"
            message = "Ainda não há casos com o voto dos dois revisores."
        return (
            LabControl(
                id=control,
                name="Concordância de Cohen (Kappa)",
                rule=f"κ ≥ {_decimal(MIN_KAPPA)} entre os revisores, antes da adjudicação",
                observed=observed,
                ok=ok,
            ),
            [] if ok else [LabIssue(control=control, step=4, message=message)],
        )

    @staticmethod
    def _independent_audit(
        cases: Sequence[LabCase], sample: Sequence[str]
    ) -> tuple[LabControl, list[LabIssue]]:
        """Amostra sorteada conferida por alguém que não rotulou."""
        control = "audit"
        picked = [c for c in cases if c.id in set(sample)]
        issues = [
            LabIssue(control=control, step=5, case_id=c.id, message="Falta o parecer do auditor.")
            for c in picked
            if c.audit is None
        ]
        approved = sum(c.audit is True for c in picked)
        rejected = [c for c in picked if c.audit is False]
        enough = bool(picked) and approved / len(picked) >= MIN_AUDIT_APPROVAL
        if rejected and not enough:
            issues += [
                LabIssue(
                    control=control,
                    step=5,
                    case_id=c.id,
                    message="O auditor reprovou a referência: corrija e audite de novo.",
                )
                for c in rejected
            ]
        return (
            LabControl(
                id=control,
                name="Correção na auditoria independente",
                rule=f"≥ {_pct(MIN_AUDIT_APPROVAL)} dos casos sorteados aprovados pelo auditor",
                observed=f"{approved} de {len(picked)} aprovados",
                ok=enough and not issues,
            ),
            issues,
        )

    @staticmethod
    def _pending(cases: Sequence[LabCase]) -> tuple[LabControl, list[LabIssue]]:
        """Nenhum voto faltando e nenhum conflito sem decisão fundamentada."""
        control = "pending"
        issues: list[LabIssue] = []
        for case in cases:
            missing = [name for name, v in zip("AB", case.votes, strict=True) if v is None]
            if missing:
                who = " e ".join(missing)
                issues.append(
                    LabIssue(
                        control=control,
                        step=4,
                        case_id=case.id,
                        message=f"Falta o voto do revisor {who}.",
                    )
                )
            elif case.in_conflict and case.adjudication is None:
                issues.append(
                    LabIssue(
                        control=control,
                        step=5,
                        case_id=case.id,
                        message="Os revisores discordam: adjudique.",
                    )
                )
            if case.adjudication is not None and not case.adjudication_reason:
                issues.append(
                    LabIssue(
                        control=control,
                        step=5,
                        case_id=case.id,
                        message="Registre o motivo da adjudicação.",
                    )
                )
        waiting = len({i.case_id for i in issues})
        return (
            LabControl(
                id=control,
                name="Pendências de adjudicação",
                rule="Nenhum voto faltando nem conflito sem decisão registrada",
                observed=count_of(waiting, "caso pendente", "casos pendentes"),
                ok=bool(cases) and not issues,
            ),
            issues,
        )
