import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { LabelEditor } from "../components/LabelEditor";
import { RunParamsEditor } from "../components/RunParamsEditor";
import { Notice, OutcomeBadge, ScoreBar, Spinner, useTooltip, VerdictBadge } from "../components/ui";
import { usePanel } from "../context";
import { int, money, ms, num, OUTCOMES, outcomeOf, STATUS_LABEL, traceLabel } from "../format";
import type { AgentAnalysis, BudgetItem, TestItemResult } from "../types";

interface Form {
  item_id: string;
  item_name: string;
  unit: string;
}

const toForm = (item: BudgetItem | null): Form => ({
  item_id: item?.item_id ?? "",
  item_name: item?.item_name ?? "",
  unit: item?.unit ?? "",
});

/**
 * Aba Testar item: roda a cascata para um item e mostra, por agente, os candidatos
 * recuperados da KB, as regras do catálogo, a decisão do LLM e o prompt.
 */
export function Playground() {
  const { config, items, params, playgroundItem, golden } = usePanel();
  const [form, setForm] = useState<Form>(() => toForm(playgroundItem));
  const [result, setResult] = useState<TestItemResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [isolated, setIsolated] = useState(false);
  const lastForm = useRef<Form | null>(null);

  /** Executa o teste do item (do formulário ou o passado). */
  async function run(f: Form = form) {
    if (!f.item_name.trim() || !params.model) return;
    setBusy(true);
    setError(null);
    try {
      const response = await api.testItem(
        {
          item_name: f.item_name.trim(),
          unit: f.unit.trim() || null,
          item_id: f.item_id.trim() || null,
          isolated,
        },
        params,
        config,
      );
      setResult(response);
      lastForm.current = f;
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  // Item vindo de outra aba ("Testar no playground"): preenche e executa.
  useEffect(() => {
    if (playgroundItem) {
      const f = toForm(playgroundItem);
      setForm(f);
      if (playgroundItem.autorun) void run(f);
    }
  }, [playgroundItem]);

  // Gabarito alterado: reconfere o último teste (a resposta do LLM vem do cache).
  useEffect(() => {
    if (lastForm.current?.item_id) void run(lastForm.current);
  }, [golden]);

  const pick = (id: string) => {
    const item = items.find((i) => i.item_id === id);
    if (item) {
      const f = toForm(item);
      setForm(f);
      void run(f);
    }
  };

  return (
    <div className="stack" style={{ gap: 20 }}>
      <div className="page-head">
        <div>
          <h2>Testar item</h2>
          <p>
            Rode a cascata para um item do dataset ou uma descrição livre. Cada agente busca candidatos na
            sua KB, aplica as regras do catálogo e o LLM escolhido decide; veja onde a cascata
            para, o ranking da busca, os descartes e o prompt enviado.
          </p>
        </div>
      </div>

      <div className="split">
        <div className="stack" style={{ gap: 16 }}>
          <section className="card stack" data-tour="playground-item">
            <h3>Item</h3>
            <label className="field">
              Carregar do dataset
              <select className="input" value="" onChange={(e) => pick(e.target.value)}>
                <option value="">Escolha um item…</option>
                {items.map((i) => (
                  <option key={i.item_id} value={i.item_id}>
                    {i.item_id} · {i.item_name}
                    {golden[i.item_id] ? "" : " (sem gabarito)"}
                  </option>
                ))}
              </select>
            </label>
            <form
              className="stack"
              onSubmit={(e) => {
                e.preventDefault();
                void run();
              }}
            >
              <label className="field">
                Descrição do item *
                <input
                  className="input"
                  value={form.item_name}
                  required
                  placeholder='ex.: Rack 19" 44U para sala online'
                  onChange={(e) => setForm({ ...form, item_name: e.target.value })}
                />
              </label>
              <div className="grid" style={{ gridTemplateColumns: "1fr 1fr", gap: 10 }}>
                <label className="field">
                  Unidade
                  <input
                    className="input"
                    value={form.unit}
                    placeholder="UN, M, M²…"
                    onChange={(e) => setForm({ ...form, unit: e.target.value })}
                  />
                </label>
                <label className="field">
                  ID (para o gabarito)
                  <input
                    className="input mono"
                    value={form.item_id}
                    placeholder="ORC-014"
                    onChange={(e) => setForm({ ...form, item_id: e.target.value })}
                  />
                </label>
              </div>
              <label className="check small">
                <input type="checkbox" checked={isolated} onChange={(e) => setIsolated(e.target.checked)} />
                <span>
                  Consultar também os agentes que a cascata não chamou
                  <span className="muted"> (uma chamada ao LLM a mais por agente)</span>
                </span>
              </label>
              <button className="btn btn-primary" type="submit" disabled={busy || !params.model || !form.item_name.trim()}>
                {busy ? <Spinner /> : "▶"} Testar
              </button>
              {result && (
                <span className="small muted">Ajustou os parâmetros? Clique em Testar de novo.</span>
              )}
            </form>
          </section>
          <section className="card" data-tour="run-params">
            <RunParamsEditor />
          </section>
        </div>

        <div className="stack" style={{ gap: 16 }}>
          {error && <Notice kind="error">{error}</Notice>}
          {busy && !result && (
            <div className="card empty row" style={{ justifyContent: "center" }}>
              <Spinner /> Consultando o LLM…
            </div>
          )}
          {!result && !error && !busy && (
            <div className="card empty">Escolha um item do dataset ou descreva um item e clique em Testar.</div>
          )}
          {result && <ResultView result={result} />}
        </div>
      </div>
    </div>
  );
}

/** Resultado da cascata: predição, etapas, gabarito e análise por agente. */
function ResultView({ result }: { result: TestItemResult }) {
  const outcome = outcomeOf(result.final.status, result.final.candidate_type);
  const executed = new Map(result.cascade.map((c) => [c.agent_name, c]));
  const analysisByAgent = Object.fromEntries(result.analysis.map((a) => [a.agent, a]));

  return (
    <>
      <section className="card stack">
        <div className="row">
          <h3>Resultado da cascata</h3>
          <span className="spacer" />
          <span className="small muted">
            total {ms(result.total_latency_ms)}
            {` · ${int(result.tokens.input)} → ${int(result.tokens.output)} tokens · custo ${money(result.cost)}`}
          </span>
        </div>
        <div className="row" style={{ gap: 20, alignItems: "flex-start" }}>
          <div>
            <div className="small muted">Classe predita</div>
            <div style={{ fontSize: 16 }}>
              <OutcomeBadge outcome={outcome} />
            </div>
          </div>
          <div style={{ minWidth: 0, flex: 1 }}>
            <div className="small muted">Candidato</div>
            <div className="cell-strong">
              {result.final.candidate ?? "—"}
              {result.final.candidate_code && <span className="mono small muted"> {result.final.candidate_code}</span>}
            </div>
          </div>
          <div>
            <div className="small muted">Confiança</div>
            <ScoreBar score={result.final.score} color={OUTCOMES[outcome].color} />
          </div>
          {result.check && (
            <div>
              <div className="small muted">Gabarito</div>
              <VerdictBadge verdict={result.check.verdict} />
              {result.check.verdict === "FAIL" && result.check.expected_outcome && (
                <div className="cell-sub">real: {OUTCOMES[result.check.expected_outcome].label}</div>
              )}
            </div>
          )}
        </div>
        {result.error_message && <Notice kind="error">{result.error_message}</Notice>}

        <div className="cascade" aria-label="Cascata de agentes">
          {result.agent_order.map((name, i) => {
            const step = executed.get(name);
            const a = analysisByAgent[name];
            const hit = step?.status === "FOUND";
            const cls = !step ? " skipped" : step.status === "ERROR" ? " err" : hit ? " hit" : "";
            return (
              <div key={name} style={{ display: "contents" }}>
                {i > 0 && <div className="cascade-arrow">→</div>}
                <div className={`cascade-step${cls}`}>
                  <div className="step-index">Etapa {i + 1}</div>
                  <div className="cell-strong">{a?.display_name ?? name}</div>
                  <div className="small">
                    {step ? (
                      <>
                        {step.status === "FOUND" ? "✓ encontrou" : step.status === "ERROR" ? "! erro" : "– sem candidato"}{" "}
                        <span className="muted">· {ms(step.latency_ms)}</span>
                      </>
                    ) : (
                      <span>não chamado (cascata encerrou antes)</span>
                    )}
                  </div>
                  {step?.trace && <div className="small muted">{traceLabel(step.trace)}</div>}
                </div>
              </div>
            );
          })}
        </div>

        <details>
          <summary>Justificativa consolidada</summary>
          <pre className="block">{result.final.justification ?? "—"}</pre>
        </details>
      </section>

      {result.item.item_id !== "TESTE" ? (
        <section className="card">
          <LabelEditor
            itemId={result.item.item_id}
            itemName={result.item.item_name}
            unit={result.item.unit}
            suggestion={{ outcome, candidate: result.final.candidate }}
          />
        </section>
      ) : (
        <Notice>Informe um ID no formulário para salvar este item no gabarito.</Notice>
      )}

      <h3>Análise por agente</h3>
      <p className="small muted" style={{ marginTop: -8 }}>
        Candidatos recuperados da KB de cada agente (posição na busca e pontuação), regras do catálogo e a
        decisão. Agentes fora da cascata só têm decisão se a consulta isolada estiver marcada.
      </p>
      {result.agent_order.map((name) =>
        analysisByAgent[name] ? <AgentCard key={name} analysis={analysisByAgent[name]} /> : null,
      )}
    </>
  );
}

/** Card de um agente: decisão, ranking da busca, descartes e prompt. */
function AgentCard({ analysis }: { analysis: AgentAnalysis }) {
  const { bind, node } = useTooltip();
  const color = OUTCOMES[analysis.candidate_type].color;
  const response = analysis.response;
  return (
    <section className="card stack">
      <div className="row">
        <span className="dot" style={{ background: color, width: 11, height: 11 }} />
        <h3>{analysis.display_name}</h3>
        <span className="pill">limiar {num(analysis.threshold, 2)}</span>
        <span className="pill">{analysis.executed_in_cascade ? "chamado na cascata" : "fora da cascata"}</span>
        {analysis.model && <span className="pill mono">{analysis.model}</span>}
        <span className="spacer" />
        <span className="small">
          decisão: <b>{response ? STATUS_LABEL[response.status] ?? response.status : "não consultado"}</b>
        </span>
      </div>
      {response?.trace && <div className="small muted">{traceLabel(response.trace)}</div>}
      {response?.justification && <p className="small text-2">{response.justification}</p>}

      <div>
        <h4 style={{ marginBottom: 8 }}>
          Candidatos recuperados ({analysis.retrieved}) — válidos pelas regras
        </h4>
        {analysis.candidates.length === 0 ? (
          <p className="small muted">Nenhum candidato válido entre os recuperados.</p>
        ) : (
          <div className="rank">
            {analysis.candidates.map((c) => (
              <div
                className="rank-row"
                key={c.code}
                {...bind(
                  <>
                    <b>{c.technical_name}</b>
                    <div className="small">
                      {c.code} · {c.unit} · posição {c.rank} na busca
                    </div>
                    <div className="small">
                      busca {num(c.retrieval_score, 2)} (palavras {num(c.lexical_score, 1)} · escrita{" "}
                      {num(c.semantic_score, 2)})
                    </div>
                    <div className="small">{c.rule}</div>
                    <div>
                      regras {num(c.score, 4)} {c.above_threshold ? "≥" : "<"} limiar {num(analysis.threshold, 2)}
                    </div>
                  </>,
                )}
              >
                <span className="rank-name">
                  <span className="mono small muted">#{c.rank} </span>
                  {c.above_threshold ? "✓ " : ""}
                  {c.technical_name} <span className="muted small">{c.code}</span>
                </span>
                <span className="row" style={{ flexWrap: "nowrap" }}>
                  <span className="rank-bar" style={{ flex: 1 }}>
                    <span
                      className="fill"
                      style={{ width: `${c.score * 100}%`, background: c.above_threshold ? color : "var(--neutral)" }}
                    />
                    <span className="thr" style={{ left: `calc(${analysis.threshold * 100}% - 1px)` }} />
                  </span>
                  <span className="small nowrap" style={{ width: 36, textAlign: "right" }}>
                    {num(c.score, 2)}
                  </span>
                </span>
              </div>
            ))}
          </div>
        )}
        <p className="small muted" style={{ marginTop: 6 }}>
          Barra = pontuação das regras do catálogo; marca preta = limiar. Quem decide é o LLM.
        </p>
      </div>

      {analysis.discarded.length > 0 && (
        <details>
          <summary>Descartados pelas regras do catálogo ({analysis.discarded.length})</summary>
          <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>
            {analysis.discarded.map((d) => (
              <li key={d.code}>
                <b>{d.technical_name}</b> <span className="muted">{d.code} · #{d.rank}</span> — {d.discard_reason}
              </li>
            ))}
          </ul>
        </details>
      )}

      <details>
        <summary>Prompt enviado ao LLM</summary>
        <div className="stack">
          <div>
            <h4 style={{ marginBottom: 4 }}>System</h4>
            <pre className="block">{analysis.prompt.system}</pre>
          </div>
          <div>
            <h4 style={{ marginBottom: 4 }}>User</h4>
            <pre className="block">{analysis.prompt.user}</pre>
          </div>
        </div>
      </details>
      {node}
    </section>
  );
}
