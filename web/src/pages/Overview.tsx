import { useEffect, useState } from "react";
import { api, useApi } from "../api";
import {
  ConfusionMatrix,
  countOutcomes,
  EvaluationKpis,
  OutcomeBar,
  SectionTitle,
} from "../components/charts";
import { DataTable, type Column } from "../components/DataTable";
import { DiffTable } from "../components/DiffTable";
import { MetricTrend, type TrendPoint } from "../components/MetricTrend";
import { ResultsTable } from "../components/ResultsTable";
import { Loading, Notice } from "../components/ui";
import { usePanel } from "../context";
import {
  dateTime,
  duration,
  int,
  money,
  ms,
  num,
  OUTCOMES,
  outcomeOf,
  pct,
  shortId,
  VERDICTS,
} from "../format";
import type { History, HistoryItem, HistoryRun, Outcome } from "../types";

/** Origem da execução em texto curto. */
const SOURCE_LABEL: Record<string, string> = {
  "main.py": "main.py",
  painel: "painel",
  importado: "importada",
  arquivo: "arquivo enviado",
};

/** Modelos distintos de uma execução ("—" se desconhecidos). */
const modelsOf = (run: HistoryRun) =>
  [...new Set(Object.values(run.models))].join(", ") || "—";

/** Rótulo de uma execução nos seletores: quando e com qual modelo (o resto fica nos detalhes abaixo). */
const runLabel = (run: HistoryRun) =>
  `${dateTime(run.executed_at)} · ${modelsOf(run)}`;

/**
 * Aba Visão geral: o histórico de execuções gravadas.
 *
 * Só lê o que foi gravado (abrir o painel não chama o modelo). Mostra a execução
 * escolhida (padrão: a última) com métricas, gráficos e itens; a evolução das
 * métricas entre execuções; a tabela do histórico; o que mudou contra a execução
 * comparada; e a estabilidade de cada item entre as execuções.
 */
export function Overview() {
  const { golden, goTo, focusRunId, clearFocusRun } = usePanel();
  // Recarrega quando o gabarito muda: todas as execuções são reavaliadas contra ele.
  const history = useApi(api.history, [golden]);
  const runs = history.data?.runs ?? [];
  // Começa na execução pedida por outra aba (ex.: a recém-importada), se houver.
  const [selectedId, setSelectedId] = useState<string | null>(focusRunId);
  const [compareId, setCompareId] = useState<string | null>(null);
  useEffect(() => {
    if (focusRunId) clearFocusRun();
  }, []);

  // Padrão: a última execução, comparada com a anterior. Mantém a escolha ao recarregar.
  useEffect(() => {
    if (!runs.length) return;
    const ids = new Set(runs.map((r) => r.run_id));
    const sel = selectedId && ids.has(selectedId) ? selectedId : runs[0].run_id;
    if (sel !== selectedId) setSelectedId(sel);
    if (compareId === null || (compareId && !ids.has(compareId))) {
      const index = runs.findIndex((r) => r.run_id === sel);
      setCompareId(runs[index + 1]?.run_id ?? "");
    }
  }, [runs]);

  const selectRun = (id: string) => {
    setSelectedId(id);
    // Comparar a execução com ela mesma não diz nada: passa para a anterior a ela.
    if (id === compareId) {
      const index = runs.findIndex((r) => r.run_id === id);
      setCompareId(runs[index + 1]?.run_id ?? "");
    }
  };

  if (history.error)
    return (
      <Notice kind="error">
        Falha ao carregar o histórico: {history.error}
      </Notice>
    );
  if (!history.data && history.loading) return <Loading what="histórico" />;
  if (!history.data) return null;

  if (runs.length === 0) {
    return (
      <div className="stack">
        <PageHead />
        <Notice>
          <div className="stack">
            <span>
              Ainda não há execução gravada no histórico (
              <code>{history.data.path}</code>). Execute um teste pela aba{" "}
              <b>Executar lote</b> ou com <code>python main.py --run</code>.
            </span>
            <div>
              <button className="btn btn-primary" onClick={() => goTo("batch")}>
                Ir para Executar lote
              </button>
            </div>
          </div>
        </Notice>
      </div>
    );
  }

  const selected = runs.find((r) => r.run_id === selectedId) ?? runs[0];
  const compared = runs.find((r) => r.run_id === compareId) ?? null;

  return (
    <div className="stack" style={{ gap: 20 }}>
      <PageHead />

      <section className="card stack run-picker" data-tour="overview-run">
        <div
          className="grid"
          style={{
            gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))",
            gap: 12,
          }}
        >
          <label className="field">
            Execução analisada
            <select
              className="input"
              value={selected.run_id}
              onChange={(e) => selectRun(e.target.value)}
            >
              {runs.map((r, i) => (
                <option key={r.run_id} value={r.run_id}>
                  {runLabel(r)}
                  {i === 0 ? " (última)" : ""}
                </option>
              ))}
            </select>
          </label>
          {runs.length > 1 && (
            <label className="field">
              Comparar com
              <select
                className="input"
                value={compareId ?? ""}
                onChange={(e) => setCompareId(e.target.value)}
              >
                <option value="">Nenhuma</option>
                {runs
                  .filter((r) => r.run_id !== selected.run_id)
                  .map((r) => (
                    <option key={r.run_id} value={r.run_id}>
                      {runLabel(r)}
                    </option>
                  ))}
              </select>
            </label>
          )}
        </div>
        <RunMeta run={selected} />
        {selected.run_id !== runs[0].run_id && (
          <Notice>
            Você está vendo uma execução antiga.{" "}
            <button
              className="btn btn-sm"
              onClick={() => selectRun(runs[0].run_id)}
            >
              Ver a última
            </button>
          </Notice>
        )}
      </section>

      {runs.length > 1 && (
        <Evolution
          runs={runs}
          selectedId={selected.run_id}
          compareId={compared?.run_id ?? null}
          onSelect={selectRun}
        />
      )}

      <RunDetail runId={selected.run_id} />

      {compared && <Changes run={selected} baseline={compared} />}

      <section className="stack">
        <div className="card-head" style={{ marginBottom: 0 }}>
          <div>
            <h3>Histórico de execuções</h3>
            <p>
              {runs.length}{" "}
              {runs.length === 1 ? "execução gravada" : "execuções gravadas"} em{" "}
              <code>{history.data.path}</code>. Métricas recalculadas contra o
              gabarito atual. Clique numa linha para analisá-la.
            </p>
          </div>
        </div>
        <RunsTable
          runs={runs}
          selectedId={selected.run_id}
          compareId={compared?.run_id ?? null}
          onSelect={selectRun}
        />
      </section>

      {runs.length > 1 && (
        <Stability history={history.data} selectedId={selected.run_id} />
      )}
    </div>
  );
}

/** Título e explicação da Visão geral. */
function PageHead() {
  return (
    <div className="page-head">
      <div>
        <h2>Visão geral das execuções</h2>
        <p>
          Histórico das execuções gravadas, conferidas contra o gabarito. Abrir
          o painel não chama o modelo: um novo teste se executa pela aba{" "}
          <b>Executar lote</b> ou com <code>python main.py --run</code>. Execuções feitas fora do
          painel entram pelo botão <b>Importar execução</b>, na aba Executar lote.
        </p>
      </div>
    </div>
  );
}

/**
 * Detalhes da execução que o seletor não mostra (data e modelo já estão nele):
 * itens e arquivo, origem, ordem dos agentes, limiares, identificador e versão.
 */
function RunMeta({ run }: { run: HistoryRun }) {
  const { config } = usePanel();
  const agentName = (name: string) =>
    config.agents.find((a) => a.name === name)?.display_name ?? name;
  const thresholds = Object.entries(run.thresholds);
  return (
    <div className="row small muted" style={{ gap: "4px 8px" }}>
      <span>
        {run.items} itens de <code>{run.dataset}</code>
      </span>
      <span>· origem {SOURCE_LABEL[run.source] ?? run.source}</span>
      {run.agent_order.length > 0 && (
        <span>· {run.agent_order.map(agentName).join(" › ")}</span>
      )}
      {thresholds.length > 0 && (
        <span>
          · limiares{" "}
          {thresholds
            .map(([a, t]) => `${agentName(a)} ${num(t, 2)}`)
            .join(", ")}
        </span>
      )}
      <span title="Identificador da execução e versão do pipeline">
        · <span className="mono">{shortId(run.run_id)}</span>
        {run.pipeline_version && ` · v${run.pipeline_version}`}
      </span>
    </div>
  );
}

/** Evolução das métricas entre execuções (múltiplos pequenos, um por métrica). */
function Evolution(props: {
  runs: HistoryRun[];
  selectedId: string;
  compareId: string | null;
  onSelect: (id: string) => void;
}) {
  const chrono = [...props.runs].reverse();
  const series = (value: (r: HistoryRun) => number | null): TrendPoint[] =>
    chrono.map((r) => ({
      runId: r.run_id,
      value: value(r),
      detail: (
        <>
          {dateTime(r.executed_at)} · {SOURCE_LABEL[r.source] ?? r.source}
          <div className="mono">{modelsOf(r)}</div>
        </>
      ),
    }));
  const common = {
    selectedId: props.selectedId,
    compareId: props.compareId,
    onSelect: props.onSelect,
  };
  const pp = (d: number) => `${d > 0 ? "+" : ""}${num(d * 100, 1)} pp`;
  return (
    <section className="stack" data-tour="overview-evolution">
      <div className="card-head" style={{ marginBottom: 0 }}>
        <div>
          <h3>Evolução entre execuções</h3>
          <p>
            Cada ponto é uma execução, da mais antiga (esquerda) para a mais
            recente. Ponto cheio = analisada; vazado = comparada. A variação é
            contra a execução comparada.
          </p>
        </div>
      </div>
      <div className="trends">
        <MetricTrend
          {...common}
          title="Acurácia"
          points={series((r) => r.evaluation.accuracy)}
          format={(v) => pct(v)}
          formatDelta={pp}
          higherIsBetter
          domain={[0, 1]}
        />
        <MetricTrend
          {...common}
          title="Precisão"
          info="Classe: dos itens que o pipeline encontrou, quantos na classe certa."
          points={series((r) => r.evaluation.found_precision)}
          format={(v) => pct(v)}
          formatDelta={pp}
          higherIsBetter
          domain={[0, 1]}
        />
        <MetricTrend
          {...common}
          title="Recall"
          info="Classe: dos itens que deviam ser encontrados, quantos foram, na classe certa."
          points={series((r) => r.evaluation.found_recall)}
          format={(v) => pct(v)}
          formatDelta={pp}
          higherIsBetter
          domain={[0, 1]}
        />
        <MetricTrend
          {...common}
          title="F1"
          info="Equilíbrio entre Precisão e Recall (média harmônica)."
          points={series((r) => r.evaluation.f1)}
          format={(v) => pct(v)}
          formatDelta={pp}
          higherIsBetter
          domain={[0, 1]}
        />
        <MetricTrend
          {...common}
          title="Especificidade"
          info="Dos itens sem equivalente no gabarito, quantos o pipeline não casou."
          points={series((r) => r.evaluation.specificity)}
          format={(v) => pct(v)}
          formatDelta={pp}
          higherIsBetter
          domain={[0, 1]}
        />
        <MetricTrend
          {...common}
          title="Acerto de classe"
          info="Classe predita igual à real, sem olhar o candidato."
          points={series((r) => r.evaluation.type_accuracy)}
          format={(v) => pct(v)}
          formatDelta={pp}
          higherIsBetter
          domain={[0, 1]}
        />
        <MetricTrend
          {...common}
          title="Acerto de candidato"
          info="Só itens com candidato informado no gabarito."
          points={series((r) => r.evaluation.candidate_accuracy)}
          format={(v) => pct(v)}
          formatDelta={pp}
          higherIsBetter
          domain={[0, 1]}
        />
        <MetricTrend
          {...common}
          title="Custo estimado"
          info="Tokens de cada chamada × preço do modelo (config/settings.toml). Respostas do cache não custam."
          points={series((r) => r.cost?.usd ?? null)}
          format={(v) => (v == null ? "—" : money({ usd: v }))}
          formatDelta={(d) =>
            `${d > 0 ? "+" : "−"}${money({ usd: Math.abs(d) })}`
          }
          higherIsBetter={false}
        />
        <MetricTrend
          {...common}
          title="Tokens do LLM"
          info="Entrada + saída da execução inteira. Respostas vindas do cache não gastam tokens."
          points={series(
            (r) => r.metrics.input_tokens + r.metrics.output_tokens,
          )}
          format={(v) => int(v)}
          formatDelta={(d) => `${d > 0 ? "+" : ""}${int(d)}`}
          higherIsBetter={false}
        />
        <MetricTrend
          {...common}
          title="Tempo por item"
          info="95% dos itens terminaram a cascata em até este tempo."
          points={series((r) => r.metrics.p95_latency_ms)}
          format={(v) => ms(v)}
          formatDelta={(d) => `${d > 0 ? "+" : ""}${num(d, 0)} ms`}
          higherIsBetter={false}
        />
      </div>
    </section>
  );
}

/** Métricas, gráficos e itens da execução escolhida. */
function RunDetail({ runId }: { runId: string }) {
  const { golden, config } = usePanel();
  const { data, error, loading } = useApi(
    () => api.results(runId),
    [runId, golden],
  );
  if (error)
    return <Notice kind="error">Falha ao carregar a execução: {error}</Notice>;
  if (!data || (loading && data.run_id !== runId))
    return <Loading what="execução" />;
  if (!data.available || !data.rows || !data.metrics || !data.evaluation) {
    return <Notice>Esta execução não pôde ser lida ({data.path}).</Notice>;
  }
  const thresholds = data.run?.thresholds ?? {};
  const thresholdByType = Object.fromEntries(
    config.agents.map((a) => [
      a.candidate_type,
      thresholds[a.name] ?? a.threshold,
    ]),
  );
  const outcomes = data.rows.map((r) => outcomeOf(r.status, r.candidate_type));

  return (
    <>
      {data.evaluation.labeled === 0 && (
        <Notice>
          Nenhum item desta execução tem gabarito ainda. Abra um item na tabela
          e aceite ou corrija a classe real para começar a medir acurácia.
        </Notice>
      )}

      <EvaluationKpis
        evaluation={data.evaluation}
        metrics={data.metrics}
        cost={data.cost}
        rows={data.rows}
      />

      <SectionTitle
        title="Distribuição"
        hint="Onde a cascata encerrou cada item e como as classes preditas se comparam com as reais."
      />
      <div className="grid grid-2">
        <section className="card">
          <div className="card-head">
            <div>
              <h3>Classes preditas</h3>
              <p>Onde a cascata encerrou cada item</p>
            </div>
          </div>
          <OutcomeBar
            counts={countOutcomes(outcomes)}
            total={outcomes.length}
          />
        </section>
        <section className="card">
          <div className="card-head">
            <div>
              <h3>Real × predito</h3>
              <p>
                Matriz de confusão: classe real (gabarito) contra a classe
                predita pelo pipeline
              </p>
            </div>
          </div>
          <ConfusionMatrix evaluation={data.evaluation} />
        </section>
      </div>

      <section className="stack" data-tour="overview-items">
        <h3>Itens da execução</h3>
        <ResultsTable
          rows={data.rows}
          evaluations={data.evaluation.items}
          thresholdByType={thresholdByType}
        />
      </section>
    </>
  );
}

/** O que mudou entre a execução analisada e a comparada. */
function Changes({ run, baseline }: { run: HistoryRun; baseline: HistoryRun }) {
  const { golden } = usePanel();
  const diff = useApi(
    () => api.compare(run.run_id, baseline.run_id),
    [run.run_id, baseline.run_id, golden],
  );
  const current = useApi(() => api.results(run.run_id), [run.run_id, golden]);
  return (
    <section className="card stack">
      <div className="card-head" style={{ marginBottom: 0 }}>
        <div>
          <h3>Mudanças em relação à execução comparada</h3>
          <p>
            Antes = {dateTime(baseline.executed_at)} ({shortId(baseline.run_id)}
            ) · depois = {dateTime(run.executed_at)} ({shortId(run.run_id)})
            {diff.data &&
              ` · ${plural(diff.data.changed.length, "item alterado", "itens alterados")}`}
            {diff.data &&
              diff.data.new_items.length > 0 &&
              ` · ${plural(diff.data.new_items.length, "item novo", "itens novos")}`}
          </p>
        </div>
      </div>
      {diff.error && <Notice kind="error">{diff.error}</Notice>}
      {!diff.data && !diff.error && <Loading what="comparação" />}
      {diff.data &&
        (diff.data.changed.length === 0 ? (
          <p className="small muted">
            Nenhum item mudou entre as duas execuções.
          </p>
        ) : (
          <DiffTable
            changed={diff.data.changed}
            rows={current.data?.rows ?? []}
            beforeLabel={`em ${dateTime(baseline.executed_at)}`}
            afterLabel={`em ${dateTime(run.executed_at)}`}
          />
        ))}
    </section>
  );
}

/** Tabela do histórico (ordenável e filtrável); a linha escolhe a execução analisada. */
function RunsTable(props: {
  runs: HistoryRun[];
  selectedId: string;
  compareId: string | null;
  onSelect: (id: string) => void;
}) {
  const columns: Column<HistoryRun>[] = [
    {
      key: "date",
      label: "Data",
      value: (r) => r.executed_at,
      filter: "none",
      className: "nowrap",
      render: (r) => (
        <>
          {dateTime(r.executed_at)}
          {r.run_id === props.selectedId && (
            <div className="cell-sub">● analisada</div>
          )}
          {r.run_id === props.compareId && (
            <div className="cell-sub">○ comparada</div>
          )}
        </>
      ),
    },
    {
      key: "id",
      label: "Execução",
      value: (r) => shortId(r.run_id),
      className: "mono",
      render: (r) => shortId(r.run_id),
    },
    {
      key: "source",
      label: "Origem",
      info: "Quem executou: main.py (--run), painel (Executar lote) ou importada (resultado de antes do histórico).",
      value: (r) => SOURCE_LABEL[r.source] ?? r.source,
      filter: "select",
      render: (r) => SOURCE_LABEL[r.source] ?? r.source,
    },
    {
      key: "model",
      label: "Modelo",
      value: modelsOf,
      filter: "select",
      className: "mono small",
      render: modelsOf,
    },
    {
      key: "items",
      label: "Itens",
      value: (r) => r.items,
      className: "num",
      render: (r) => r.items,
    },
    {
      key: "accuracy",
      label: "Acurácia",
      info: "Resultado final: classe e candidato certos, entre os itens com gabarito.",
      value: (r) => r.evaluation.accuracy,
      className: "num",
      render: (r) => pct(r.evaluation.accuracy),
    },
    {
      key: "precision",
      label: "Precisão",
      value: (r) => r.evaluation.found_precision,
      className: "num",
      render: (r) => pct(r.evaluation.found_precision),
    },
    {
      key: "recall",
      label: "Recall",
      value: (r) => r.evaluation.found_recall,
      className: "num",
      render: (r) => pct(r.evaluation.found_recall),
    },
    {
      key: "f1",
      label: "F1",
      info: "Equilíbrio entre Precisão e Recall (média harmônica).",
      value: (r) => r.evaluation.f1,
      className: "num",
      render: (r) => pct(r.evaluation.f1),
    },
    {
      key: "specificity",
      label: "Especif.",
      info: "Especificidade: dos itens sem equivalente no gabarito, quantos o pipeline não casou.",
      value: (r) => r.evaluation.specificity,
      className: "num",
      render: (r) => pct(r.evaluation.specificity),
    },
    {
      key: "candidate",
      label: "Acerto cand.",
      info: "Acerto do candidato exato, só nos itens com candidato no gabarito.",
      value: (r) => r.evaluation.candidate_accuracy,
      className: "num",
      render: (r) => pct(r.evaluation.candidate_accuracy),
    },
    {
      key: "tokens",
      label: "Tokens",
      value: (r) => r.metrics.input_tokens + r.metrics.output_tokens,
      className: "num",
      render: (r) => int(r.metrics.input_tokens + r.metrics.output_tokens),
    },
    {
      key: "cost",
      label: "Custo",
      info: "Custo estimado: tokens × preço do modelo. Respostas do cache não custam.",
      value: (r) => r.cost?.usd ?? null,
      className: "num nowrap",
      render: (r) => (r.cost ? money(r.cost) : "—"),
    },
    {
      key: "p95",
      label: "Tempo por item",
      value: (r) => r.metrics.p95_latency_ms,
      className: "num nowrap",
      render: (r) => duration(r.metrics.p95_latency_ms),
    },
  ];
  return (
    <DataTable
      label="Histórico de execuções"
      rows={props.runs}
      columns={columns}
      rowKey={(r) => r.run_id}
      onRowClick={(r) => props.onSelect(r.run_id)}
      rowClassName={(r) => (r.run_id === props.selectedId ? "selected" : "")}
    />
  );
}

/** Estabilidade de cada item: quantas predições diferentes teve e quanto acertou ao longo das execuções. */
function Stability({
  history,
  selectedId,
}: {
  history: History;
  selectedId: string;
}) {
  const chrono = [...history.runs].reverse();
  const rows = history.items.map((item) => {
    const seen = chrono.filter((r) => item.runs[r.run_id]);
    const outcomes = seen.map((r) => outcomeOfHistory(item, r.run_id));
    const labeled = seen.filter(
      (r) => item.runs[r.run_id].verdict !== "UNLABELED",
    );
    const passed = labeled.filter(
      (r) => item.runs[r.run_id].verdict === "PASS",
    ).length;
    const distinct = new Set(outcomes).size;
    return {
      item,
      runs: seen.length,
      distinct,
      stable: distinct <= 1 ? "Estável" : "Mudou",
      hitRate: labeled.length ? passed / labeled.length : null,
      current: item.runs[selectedId]
        ? outcomeOfHistory(item, selectedId)
        : null,
    };
  });
  type Row = (typeof rows)[number];
  const columns: Column<Row>[] = [
    {
      key: "item",
      label: "Item",
      value: (r) => `${r.item.item_id} ${r.item.item_name}`,
      render: (r) => (
        <>
          <span className="mono small muted">{r.item.item_id}</span>{" "}
          <span className="cell-strong">{r.item.item_name}</span>
        </>
      ),
    },
    {
      key: "stable",
      label: "Situação",
      info: "Estável = a mesma classe predita em todas as execuções; Mudou = teve classes preditas diferentes.",
      value: (r) => r.stable,
      filter: "select",
      render: (r) =>
        r.distinct > 1 ? (
          <b>↻ Mudou</b>
        ) : (
          <span className="muted">Estável</span>
        ),
    },
    {
      key: "distinct",
      label: "Classes preditas distintas",
      value: (r) => r.distinct,
      className: "num",
      render: (r) => r.distinct,
    },
    {
      key: "hit",
      label: "Taxa de acerto",
      info: "Em quantas execuções a classe predita conferiu com a real (só conta execuções em que o item tinha gabarito).",
      value: (r) => r.hitRate,
      className: "num",
      render: (r) => pct(r.hitRate, 0),
    },
    {
      key: "timeline",
      label: "Linha do tempo",
      info: "Uma marca por execução, da mais antiga para a mais recente: cor = classe predita; contorno vermelho = divergiu da classe real. Passe o mouse para ver os detalhes.",
      render: (r) => (
        <span className="timeline">
          {chrono.map((run) => {
            const p = r.item.runs[run.run_id];
            if (!p)
              return (
                <span
                  key={run.run_id}
                  className="tl-mark empty"
                  title={`${dateTime(run.executed_at)}: não executado`}
                />
              );
            const outcome = outcomeOfHistory(r.item, run.run_id);
            return (
              <span
                key={run.run_id}
                className={`tl-mark${p.verdict === "FAIL" || p.verdict === "ERROR" ? " miss" : ""}${run.run_id === selectedId ? " current" : ""}`}
                style={{ background: OUTCOMES[outcome].color }}
                title={`${dateTime(run.executed_at)}: ${OUTCOMES[outcome].label}${p.candidate ? ` (${p.candidate})` : ""} · ${VERDICTS[p.verdict].label}`}
              />
            );
          })}
        </span>
      ),
    },
    {
      key: "current",
      label: "Na analisada",
      value: (r) => (r.current ? OUTCOMES[r.current].label : null),
      filter: "select",
      render: (r) =>
        r.current ? (
          OUTCOMES[r.current].label
        ) : (
          <span className="muted">—</span>
        ),
    },
  ];
  const changed = rows.filter((r) => r.distinct > 1).length;
  return (
    <section className="stack" data-tour="overview-stability">
      <div className="card-head" style={{ marginBottom: 0 }}>
        <div>
          <h3>Estabilidade dos itens entre execuções</h3>
          <p>
            {changed} de {rows.length} itens tiveram classes preditas diferentes
            ao longo de {chrono.length} execuções. Itens que mudam muito
            costumam ser ambíguos ou estar perto do limiar.
          </p>
        </div>
      </div>
      <DataTable
        label="Estabilidade dos itens"
        rows={rows}
        columns={columns}
        rowKey={(r) => r.item.item_id}
      />
    </section>
  );
}

/** "1 item" / "3 itens". */
const plural = (n: number, one: string, many: string) =>
  `${n} ${n === 1 ? one : many}`;

/** Predição de um item numa execução do histórico. */
const outcomeOfHistory = (item: HistoryItem, runId: string): Outcome => {
  const p = item.runs[runId];
  return outcomeOf(p.status, p.candidate_type);
};
