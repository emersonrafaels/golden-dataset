import { useMemo, useState } from "react";
import { usePanel } from "../context";
import { dateTime, ms, OUTCOME_ORDER, OUTCOMES, outcomeOf, parseLatencies, parseTraces, traceLabel, VERDICTS } from "../format";
import type { ItemEvaluation, Outcome, ResultRow, Verdict } from "../types";
import { DataTable, type Column } from "./DataTable";
import { LabelEditor } from "./LabelEditor";
import { Drawer, OutcomeBadge, ScoreBar, VerdictBadge } from "./ui";

const VERDICT_ORDER: Verdict[] = ["PASS", "FAIL", "ERROR", "UNLABELED"];

/**
 * Tabela de resultados: busca, filtros rápidos por predição e por conferência, e
 * ordenação/filtro por coluna. A linha abre o detalhe.
 */
export function ResultsTable(props: {
  rows: ResultRow[];
  evaluations: ItemEvaluation[];
  /** Limiar por tipo de candidato usado na execução (marca na barra de score). */
  thresholdByType: Record<string, number>;
}) {
  const { config } = usePanel();
  const [query, setQuery] = useState("");
  const [outcomes, setOutcomes] = useState<Set<Outcome>>(new Set());
  const [verdicts, setVerdicts] = useState<Set<Verdict>>(new Set());
  const [selected, setSelected] = useState<string | null>(null);

  const evalById = useMemo(
    () => Object.fromEntries(props.evaluations.map((e) => [e.item_id, e])),
    [props.evaluations],
  );
  const agentLabel = useMemo(
    () => Object.fromEntries(config.agents.map((a) => [a.name, a.display_name])),
    [config.agents],
  );

  const enriched = props.rows.map((row) => ({
    row,
    outcome: outcomeOf(row.status, row.candidate_type),
    verdict: (evalById[row.item_id]?.verdict ?? "UNLABELED") as Verdict,
  }));
  const q = query.trim().toLowerCase();
  const visible = enriched.filter(
    ({ row, outcome, verdict }) =>
      (!q || `${row.item_id} ${row.item_name} ${row.candidate ?? ""}`.toLowerCase().includes(q)) &&
      (outcomes.size === 0 || outcomes.has(outcome)) &&
      (verdicts.size === 0 || verdicts.has(verdict)),
  );

  const toggle = <T,>(set: Set<T>, value: T, apply: (s: Set<T>) => void) => {
    const next = new Set(set);
    if (next.has(value)) next.delete(value);
    else next.add(value);
    apply(next);
  };
  const countBy = <K extends string>(key: "outcome" | "verdict", value: K) =>
    enriched.filter((e) => e[key] === value).length;

  const current = enriched.find((e) => e.row.item_id === selected) ?? null;
  const agentsOf = (row: ResultRow) =>
    (row.executed_agents ?? "")
      .split(" > ")
      .filter(Boolean)
      .map((a) => agentLabel[a] ?? a)
      .join(" › ");

  const columns: Column<(typeof enriched)[number]>[] = [
    {
      key: "id",
      label: "ID",
      info: "Identificador do item no CSV de entrada.",
      value: (e) => e.row.item_id,
      className: "mono nowrap",
      render: (e) => e.row.item_id,
    },
    {
      key: "item",
      label: "Item do orçamento",
      info: "Descrição e unidade do item, como vieram do orçamento. É a entrada do modelo.",
      value: (e) => `${e.row.item_name} ${e.row.unit ?? ""}`,
      render: (e) => (
        <>
          <div className="cell-strong">{e.row.item_name}</div>
          {e.row.unit && <div className="cell-sub">{e.row.unit}</div>}
        </>
      ),
    },
    {
      key: "prediction",
      label: "Classe predita",
      info: (
        <>
          Classe que o pipeline previu para o item: o catálogo em que a cascata achou um equivalente
          (Material Banco, NLPU Pricing ou LPU), <b>Não encontrado</b> ou <b>Erro técnico</b>.
        </>
      ),
      value: (e) => OUTCOMES[e.outcome].label,
      filter: "select",
      render: (e) => <OutcomeBadge outcome={e.outcome} />,
    },
    {
      key: "candidate",
      label: "Candidato",
      info: "Item do catálogo que o LLM escolheu como equivalente técnico. Vazio quando não encontrou.",
      value: (e) => e.row.candidate,
      render: (e) => <span style={{ display: "block", maxWidth: 260 }}>{e.row.candidate ?? <span className="muted">—</span>}</span>,
    },
    {
      key: "score",
      label: "Confiança",
      info: (
        <>
          Confiança da decisão, de 0 a 1. A marca preta na barra é o <b>limiar</b> do agente: abaixo dele o
          candidato é descartado. Filtro: valor mínimo (ex.: 0,8).
        </>
      ),
      value: (e) => e.row.score,
      render: (e) => (
        <ScoreBar
          score={e.row.score}
          threshold={e.row.candidate_type ? props.thresholdByType[e.row.candidate_type] : undefined}
          color={OUTCOMES[e.outcome].color}
        />
      ),
    },
    {
      key: "check",
      label: "Conferência",
      info: (
        <>
          Classe predita comparada com a <b>classe real</b> do gabarito: <b>Confere</b>, <b>Diverge</b>, <b>Erro</b> ou{" "}
          <b>Sem gabarito</b> (item ainda sem classe real, fica fora das métricas).
        </>
      ),
      value: (e) => VERDICTS[e.verdict].label,
      filter: "select",
      render: (e) => {
        const ev = evalById[e.row.item_id];
        return (
          <>
            <VerdictBadge verdict={e.verdict} />
            {ev && ev.verdict === "FAIL" && (
              <div className="cell-sub">
                real: {ev.expected_outcome ? OUTCOMES[ev.expected_outcome].label : "—"}
                {ev.candidate_ok === false && " · candidato diferente"}
              </div>
            )}
          </>
        );
      },
    },
    {
      key: "cascade",
      label: "Cascata",
      info: "Agentes consultados, na ordem. A cascata para no primeiro que encontra um equivalente.",
      value: (e) => agentsOf(e.row),
      filter: "select",
      className: "small text-2",
      render: (e) => agentsOf(e.row),
    },
    {
      key: "latency",
      label: "Tempo",
      info: "Tempo total do item na cascata, somando as chamadas ao LLM. Filtro: mínimo em ms.",
      value: (e) => e.row.latency_ms,
      className: "num small",
      render: (e) => ms(e.row.latency_ms),
    },
  ];

  return (
    <div className="stack">
      <div className="row">
        <input
          className="input"
          style={{ maxWidth: 280 }}
          placeholder="Buscar por ID, item ou candidato…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          aria-label="Buscar"
        />
        <div className="chips" aria-label="Filtrar por classe predita">
          {OUTCOME_ORDER.filter((o) => countBy("outcome", o) > 0).map((o) => (
            <button
              key={o}
              className="chip"
              aria-pressed={outcomes.has(o)}
              onClick={() => toggle(outcomes, o, setOutcomes)}
            >
              <span className="dot" style={{ background: OUTCOMES[o].color }} />
              {OUTCOMES[o].label} <span className="count">{countBy("outcome", o)}</span>
            </button>
          ))}
        </div>
        <div className="chips" aria-label="Filtrar por conferência">
          {VERDICT_ORDER.filter((v) => countBy("verdict", v) > 0).map((v) => (
            <button
              key={v}
              className="chip"
              aria-pressed={verdicts.has(v)}
              onClick={() => toggle(verdicts, v, setVerdicts)}
            >
              <span aria-hidden style={{ color: VERDICTS[v].color, fontWeight: 700 }}>
                {VERDICTS[v].icon}
              </span>
              {VERDICTS[v].label} <span className="count">{countBy("verdict", v)}</span>
            </button>
          ))}
        </div>
      </div>

      <DataTable
        label="Itens do resultado"
        rows={visible}
        columns={columns}
        rowKey={(e) => e.row.item_id}
        onRowClick={(e) => setSelected(e.row.item_id)}
        rowClassName={(e) => (selected === e.row.item_id ? "selected" : "")}
        empty="Nenhum item com esses filtros."
      />
      <p className="small muted">
        Clique numa linha para ver a justificativa e corrigir a classe real no gabarito. Clique no título de uma
        coluna para ordenar; use a linha de filtros logo abaixo dos títulos para filtrar.
      </p>

      {current && (
        <ItemDrawer
          row={current.row}
          outcome={current.outcome}
          evaluation={evalById[current.row.item_id]}
          agentLabel={agentLabel}
          onClose={() => setSelected(null)}
        />
      )}
    </div>
  );
}

/** Detalhe de um item: resultado, justificativa, cascata (latência e LLM) e editor do gabarito. */
function ItemDrawer(props: {
  row: ResultRow;
  outcome: Outcome;
  evaluation?: ItemEvaluation;
  agentLabel: Record<string, string>;
  onClose: () => void;
}) {
  const { openInPlayground } = usePanel();
  const { row, outcome, evaluation } = props;
  const latencies = parseLatencies(row.latency_by_agent_ms);
  const traces = parseTraces(row.trace_by_agent);
  const maxLatency = Math.max(0.0001, ...Object.values(latencies));

  return (
    <Drawer
      onClose={props.onClose}
      title={
        <>
          <div className="mono small muted">{row.item_id}</div>
          <h2 style={{ marginTop: 2 }}>{row.item_name}</h2>
          <div className="small muted">Unidade: {row.unit ?? "não informada"}</div>
        </>
      }
    >
      <div className="row">
        <button
          className="btn btn-sm"
          onClick={() => openInPlayground({ item_id: row.item_id, item_name: row.item_name, unit: row.unit })}
        >
          ▶ Testar este item
        </button>
      </div>

      <section className="stack">
        <h3>Resultado do pipeline</h3>
        <dl className="kv">
          <dt>Classe predita</dt>
          <dd>
            <OutcomeBadge outcome={outcome} />
          </dd>
          <dt>Candidato</dt>
          <dd>
            {row.candidate ?? "—"}
            {row.candidate_code && <span className="mono small muted"> {row.candidate_code}</span>}
          </dd>
          <dt>Confiança</dt>
          <dd>
            <ScoreBar score={row.score} color={OUTCOMES[outcome].color} />
          </dd>
          <dt>Conferência</dt>
          <dd>
            <VerdictBadge verdict={evaluation?.verdict ?? "UNLABELED"} />
            {evaluation && evaluation.verdict !== "UNLABELED" && (
              <div className="small muted" style={{ marginTop: 4 }}>
                status {evaluation.status_ok ? "✓" : "✕"} · tipo {evaluation.type_ok ? "✓" : "✕"} · candidato{" "}
                {evaluation.candidate_ok == null ? "não conferido" : evaluation.candidate_ok ? "✓" : "✕"}
              </div>
            )}
          </dd>
          <dt>Execução</dt>
          <dd className="small">
            {dateTime(row.executed_at)} · <span className="mono">{row.pipeline_version}</span>
          </dd>
        </dl>
        <div>
          <h4 style={{ marginBottom: 6 }}>Justificativa</h4>
          <pre className="block">{row.justification ?? "—"}</pre>
        </div>
        {row.error_message && (
          <div>
            <h4 style={{ marginBottom: 6 }}>Erro</h4>
            <pre className="block">{row.error_message}</pre>
          </div>
        )}
      </section>

      {Object.keys(latencies).length > 0 && (
        <section className="stack">
          <h3>Cascata por agente</h3>
          <div className="rank">
            {Object.entries(latencies).map(([agent, value], i) => (
              <div className="rank-row" key={agent}>
                <span className="rank-name">
                  {i + 1}. {props.agentLabel[agent] ?? agent}
                  {traces[agent] && <div className="cell-sub">{traceLabel(traces[agent])}</div>}
                </span>
                <span className="row" style={{ flexWrap: "nowrap" }}>
                  <span className="rank-bar" style={{ flex: 1 }}>
                    <span className="fill" style={{ width: `${(value / maxLatency) * 100}%`, background: "var(--neutral)" }} />
                  </span>
                  <span className="small nowrap" style={{ width: 64, textAlign: "right" }}>
                    {ms(value)}
                  </span>
                </span>
              </div>
            ))}
          </div>
        </section>
      )}

      <section className="card" style={{ background: "var(--surface-2)" }}>
        <LabelEditor
          itemId={row.item_id}
          itemName={row.item_name}
          unit={row.unit}
          suggestion={{ outcome, candidate: row.candidate }}
        />
      </section>
    </Drawer>
  );
}
