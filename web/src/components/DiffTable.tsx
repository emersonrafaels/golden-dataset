import type { ReactNode } from "react";
import { usePanel } from "../context";
import { num, OUTCOMES, outcomeOf } from "../format";
import type { CandidateType, DiffEntry, GoldenLabel, Outcome, ResultRow } from "../types";
import { DataTable, type Column } from "./DataTable";
import { OutcomeBadge } from "./ui";

/** Classe predita de um item num momento (antes ou agora). */
interface Prediction {
  outcome: Outcome;
  candidate: string | null;
  score: number | null;
}

/** Efeito da mudança, comparando com a classe real (gabarito). */
type Effect = "fixed" | "broke" | "still_wrong" | "still_right" | "unlabeled";

const EFFECT: Record<Effect, { label: string; icon: string; color: string; hint: string }> = {
  fixed: { label: "Passou a acertar", icon: "✓", color: "var(--good)", hint: "antes errava, agora confere com a classe real" },
  broke: { label: "Passou a errar", icon: "✕", color: "var(--critical)", hint: "antes conferia, agora diverge da classe real" },
  still_wrong: { label: "Continua errado", icon: "!", color: "var(--serious)", hint: "mudou, mas segue diferente da classe real" },
  still_right: { label: "Continua certo", icon: "=", color: "var(--muted)", hint: "mudou só um detalhe (ex.: confiança) e segue certo" },
  unlabeled: { label: "Sem gabarito", icon: "○", color: "var(--muted)", hint: "o item não tem classe real definida" },
};

/** Classe real do gabarito como `Outcome`. */
const realOutcome = (label: GoldenLabel): Outcome => (label.expected_candidate_type ?? "NOT_FOUND") as Outcome;

/** A predição confere com o gabarito? (classe e, se informado, o candidato exato) */
function matches(p: Prediction, label: GoldenLabel): boolean {
  if (p.outcome !== realOutcome(label)) return false;
  if (!label.expected_candidate || p.outcome === "NOT_FOUND") return true;
  return (p.candidate ?? "").trim().toLowerCase() === label.expected_candidate.trim().toLowerCase();
}

/** Monta a predição de "agora" (linha atual) e a de "antes" (linha atual + valores antigos). */
function predictions(entry: DiffEntry, row: ResultRow | undefined): { before: Prediction; after: Prediction } {
  const now = {
    status: row?.status ?? (entry.fields.status?.after as string) ?? "NOT_FOUND",
    candidate_type: row?.candidate_type ?? (entry.fields.candidate_type?.after as string | null) ?? null,
    candidate: row?.candidate ?? (entry.fields.candidate?.after as string | null) ?? null,
    score: row?.score ?? (entry.fields.score?.after as number | null) ?? null,
  };
  const was = { ...now };
  for (const [field, change] of Object.entries(entry.fields)) {
    (was as Record<string, unknown>)[field] = change.before;
  }
  const toPrediction = (v: typeof now): Prediction => ({
    outcome: outcomeOf(v.status, v.candidate_type as CandidateType | null),
    candidate: v.candidate,
    score: v.score,
  });
  return { before: toPrediction(was), after: toPrediction(now) };
}

/** Classe predita em uma célula: classe, candidato e confiança. */
function PredictionCell({ p, faded }: { p: Prediction; faded?: boolean }): ReactNode {
  return (
    <div style={{ opacity: faded ? 0.75 : 1 }}>
      <OutcomeBadge outcome={p.outcome} />
      {p.candidate && <div className="cell-sub">{p.candidate}</div>}
      {p.score != null && <div className="cell-sub">confiança {num(p.score, 2)}</div>}
    </div>
  );
}

/**
 * Itens que mudaram entre duas execuções, lado a lado: a classe real (gabarito), o que o
 * agente predisse antes e agora, e o efeito da mudança (passou a acertar, passou a errar…).
 *
 * @param changed Itens alterados, com os campos antes/depois.
 * @param rows Linhas da execução "agora" (para os campos que não mudaram).
 * @param beforeLabel Nome da execução "antes" (ex.: a data).
 * @param afterLabel Nome da execução "agora".
 */
export function DiffTable({
  changed,
  rows,
  beforeLabel = "antes",
  afterLabel = "agora",
}: {
  changed: DiffEntry[];
  rows: ResultRow[];
  beforeLabel?: string;
  afterLabel?: string;
}) {
  const { golden } = usePanel();
  const rowById = new Map(rows.map((r) => [r.item_id, r]));
  const data = changed.map((entry) => {
    const { before, after } = predictions(entry, rowById.get(entry.item_id));
    const label = golden[entry.item_id];
    let effect: Effect = "unlabeled";
    if (label) {
      const was = matches(before, label);
      const now = matches(after, label);
      effect = now && !was ? "fixed" : was && !now ? "broke" : now ? "still_right" : "still_wrong";
    }
    return { entry, before, after, label, effect };
  });
  type Row = (typeof data)[number];

  const columns: Column<Row>[] = [
    { key: "id", label: "ID", value: (r) => r.entry.item_id, className: "mono nowrap", render: (r) => r.entry.item_id },
    { key: "item", label: "Item", value: (r) => r.entry.item_name, render: (r) => <span className="cell-strong">{r.entry.item_name}</span> },
    {
      key: "real",
      label: "Classe real",
      info: "A resposta correta, definida no gabarito por quem conhece o item.",
      value: (r) => (r.label ? OUTCOMES[realOutcome(r.label)].label : "Sem gabarito"),
      filter: "select",
      render: (r) =>
        r.label ? (
          <>
            <OutcomeBadge outcome={realOutcome(r.label)} />
            {r.label.expected_candidate && <div className="cell-sub">{r.label.expected_candidate}</div>}
          </>
        ) : (
          <span className="muted">sem gabarito</span>
        ),
    },
    {
      key: "before",
      label: `Predito ${beforeLabel}`,
      info: "O que o agente respondeu na execução de comparação.",
      value: (r) => OUTCOMES[r.before.outcome].label,
      filter: "select",
      render: (r) => <PredictionCell p={r.before} faded />,
    },
    {
      key: "after",
      label: `Predito ${afterLabel}`,
      info: "O que o agente respondeu nesta execução.",
      value: (r) => OUTCOMES[r.after.outcome].label,
      filter: "select",
      render: (r) => <PredictionCell p={r.after} />,
    },
    {
      key: "effect",
      label: "Efeito",
      info: "Comparação das duas respostas com a classe real: passou a acertar, passou a errar, continua errado ou continua certo.",
      value: (r) => EFFECT[r.effect].label,
      filter: "select",
      render: (r) => (
        <span className="verdict" title={EFFECT[r.effect].hint}>
          <span className="verdict-icon" style={{ background: EFFECT[r.effect].color }}>
            {EFFECT[r.effect].icon}
          </span>
          {EFFECT[r.effect].label}
        </span>
      ),
    },
  ];
  return <DataTable label="Mudanças entre execuções" rows={data} columns={columns} rowKey={(r) => r.entry.item_id} />;
}
