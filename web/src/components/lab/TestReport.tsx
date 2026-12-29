import { useState } from "react";
import { usePanel } from "../../context";
import { dateTime, duration, int, money, num, pct, tokens } from "../../format";
import type { LabKind, LabSuite, LabSuiteResult, LabTestItem, LabTestReport, LabVersion } from "../../types";
import { ConfusionTable } from "../charts";
import { DataTable, type Column } from "../DataTable";
import { VerdictBadge } from "../ui";
import { classesOf, SPLITS, SUITES } from "./labMeta";
import { VoteBadge } from "./LabSteps";

export const DECISIONS = {
  APPROVED: { label: "Aprovar", icon: "✓", cls: "ok" },
  BLOCKED: { label: "Bloquear", icon: "✕", cls: "bad" },
  COLLECT_MORE: { label: "Coletar mais", icon: "…", cls: "more" },
} as const;

/** Decisão curta para as tabelas. */
export const decisionText = (d: LabTestReport["decision"]) => (d ? `${DECISIONS[d].icon} ${DECISIONS[d].label}` : "—");

/** Medidas que não são porcentagem: distância em níveis e índices de 0 a 1 (ou de −1 a 1). */
const INDEXES = new Set(["distance", "qwk", "mrr", "ndcg"]);
export const metricValue = (name: string, value: number | undefined) =>
  INDEXES.has(name) ? num(value) : pct(value, 0);

const verdictOf = (i: LabTestItem) =>
  i.ok === null ? "UNLABELED" : i.predicted.label === "ERROR" ? "ERROR" : i.ok ? "PASS" : "FAIL";

/** Acerto observado e intervalo de ~95% numa escala de 0 a 100%, com a marca do mínimo. */
function IntervalBar(props: { value: number; low: number; high: number; minimum?: number }) {
  const at = (v: number) => `${v * 100}%`;
  const text =
    `Acerto de ${pct(props.value, 0)}, intervalo de ${pct(props.low, 0)} a ${pct(props.high, 0)}` +
    (props.minimum != null ? `, mínimo de ${pct(props.minimum, 0)}` : "");
  return (
    <div className="lab-interval" role="img" aria-label={text} title={text}>
      <div className="lab-interval-track">
        <span className="range" style={{ left: at(props.low), width: at(props.high - props.low) }} />
        {props.minimum != null && <span className="min" style={{ left: at(props.minimum) }} />}
        <span className="point" style={{ left: at(props.value) }} />
      </div>
      <div className="lab-interval-axis" aria-hidden>
        <span>0%</span>
        <span>50%</span>
        <span>100%</span>
      </div>
    </div>
  );
}

/** Precisão, recall e F1 de cada classe, rótulo ou tipo de entidade. */
function ClassTable({ kind, result }: { kind: LabKind; result: LabSuiteResult }) {
  return (
    <div className="table-wrap">
      <table aria-label={`Medidas por ${kind.table_name.toLowerCase()}`}>
        <thead>
          <tr>
            <th>{kind.table_name}</th>
            <th className="num">Precisão</th>
            <th className="num">Recall</th>
            <th className="num">F1</th>
            <th className="num">Casos</th>
          </tr>
        </thead>
        <tbody>
          {result.table.map((r) => (
            <tr key={r.name}>
              <td className="cell-strong">{r.name}</td>
              <td className="num">{pct(r.precision, 0)}</td>
              <td className="num">{pct(r.recall, 0)}</td>
              <td className="num">{pct(r.f1, 0)}</td>
              <td className="num">{r.support}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function SuiteCard(props: { suite: LabSuite; report: LabTestReport; version: LabVersion; kind: LabKind }) {
  const { suite, report, kind } = props;
  const { task } = props.version;
  const s = report.suites[suite];
  const classes = classesOf(task);
  const metricName = (name: string) => (kind.metrics[name] ?? name).replace("@k", `@${task.top_k}`);
  if (s.accuracy == null || s.low == null || s.high == null)
    return (
      <section className="lab-suite">
        <div className="kpi-label">{SUITES[suite].label}</div>
        <p className="muted">Sem casos pontuáveis neste conjunto.</p>
      </section>
    );
  return (
    <section className="lab-suite">
      <div className="kpi-label">{SUITES[suite].label}</div>
      <div className="kpi-value">{pct(s.accuracy, 0)}</div>
      <p className="kpi-sub">
        {s.passed} de {s.n} corretos · intervalo de ~95%: {pct(s.low, 0)} a {pct(s.high, 0)}
        {suite === "core" && ` · mínimo ${pct(task.min_accuracy, 0)}`}
      </p>
      <IntervalBar value={s.accuracy} low={s.low} high={s.high} minimum={suite === "core" ? task.min_accuracy : undefined} />
      {Object.keys(s.metrics).length > 0 && (
        <dl className="lab-metrics">
          {Object.entries(s.metrics).map(([name, value]) => (
            <div key={name}>
              <dt>{metricName(name)}</dt>
              <dd>{metricValue(name, value)}</dd>
            </div>
          ))}
        </dl>
      )}
      {s.table.length > 0 && <ClassTable kind={kind} result={s} />}
      <details>
        <summary>Matriz real × predito</summary>
        <ConfusionTable
          rows={classes.filter((c) => c.id !== task.abstain_label)}
          cols={report.technical_errors ? [...classes, { id: "ERROR", label: "Erro técnico" }] : classes}
          count={(real, predicted) =>
            report.items.filter((i) => i.suite === suite && i.expected.label === real && i.predicted.label === predicted).length
          }
          note={kind.answer_name ? "Mostra só a classe; o conteúdo é conferido caso a caso." : undefined}
        />
      </details>
    </section>
  );
}

function Stat({ label, value, sub }: { label: string; value: string; sub: string }) {
  return (
    <div className="kpi">
      <div className="kpi-label">{label}</div>
      <div className="kpi-value">{value}</div>
      <div className="kpi-sub">{sub}</div>
    </div>
  );
}

/** Todos os testes do conjunto lado a lado, para escolher entre agentes e versões do mesmo agente. */
function Comparison(props: {
  report: LabTestReport;
  kind: LabKind;
  topK: number;
  tests: LabTestReport[];
  onSelect: (id: string) => void;
}) {
  const { report, kind, tests } = props;
  const others = tests.filter((t) => t.test_id !== report.test_id);
  const [otherId, setOtherId] = useState("");
  const other = others.find((t) => t.test_id === otherId);
  const metrics = Object.keys(kind.metrics).filter((m) => tests.some((t) => m in t.suites.core.metrics));

  // Comparação pareada: os mesmos casos nos dois testes.
  const before = other && new Map(other.items.map((i) => [i.id, i.ok]));
  const flips = (now: boolean) => report.items.filter((i) => i.ok === now && before?.get(i.id) === !now);
  const names = (list: LabTestItem[]) => (list.length ? list.map((i) => `${i.id} ${i.text}`).join("; ") : "nenhum");

  return (
    <section className="stack">
      <h3>Compare com os outros testes</h3>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Sistema</th>
              <th>Decisão</th>
              <th className="num">Núcleo</th>
              <th className="num">Desafio</th>
              {metrics.map((m) => (
                <th className="num" key={m}>
                  {kind.metrics[m].replace("@k", `@${props.topK}`)}
                </th>
              ))}
              <th className="num">Impeditivos</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {tests.map((t) => (
              <tr key={t.test_id} className={t.test_id === report.test_id ? "selected" : ""}>
                <td>
                  <div className="cell-strong">{t.system}</div>
                  <div className="cell-sub nowrap">{dateTime(t.executed_at)}</div>
                </td>
                <td className="nowrap">{decisionText(t.decision)}</td>
                <td className="num">{pct(t.suites.core.accuracy, 0)}</td>
                <td className="num">{pct(t.suites.challenge.accuracy, 0)}</td>
                {metrics.map((m) => (
                  <td className="num" key={m}>
                    {metricValue(m, t.suites.core.metrics[m])}
                  </td>
                ))}
                <td className="num">{t.critical_errors}</td>
                <td>
                  {t.test_id === report.test_id ? (
                    <span className="small muted">aberto</span>
                  ) : (
                    <button className="btn btn-sm" onClick={() => props.onSelect(t.test_id)}>
                      Abrir
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {metrics.length > 0 && <p className="small muted">As medidas entre Desafio e Impeditivos são do núcleo representativo.</p>}
      <label className="field" style={{ maxWidth: 460 }}>
        Comparar o teste aberto, caso a caso, com
        <select className="input" value={otherId} onChange={(e) => setOtherId(e.target.value)}>
          <option value="">Escolha outro teste…</option>
          {others.map((t) => (
            <option key={t.test_id} value={t.test_id}>
              {t.system} · {dateTime(t.executed_at)}
            </option>
          ))}
        </select>
      </label>
      {other && (
        <dl className="kv">
          <dt>Só o teste aberto acerta ({flips(true).length})</dt>
          <dd>{names(flips(true))}</dd>
          <dt>Só o outro acerta ({flips(false).length})</dt>
          <dd>{names(flips(false))}</dd>
        </dl>
      )}
    </section>
  );
}

/** Relatório de um teste: decisão, métricas por recorte, consumo, comparação e casos. */
export function TestReport(props: {
  report: LabTestReport;
  version: LabVersion;
  kind: LabKind;
  tests: LabTestReport[];
  onSelect: (id: string) => void;
}) {
  const { report, version, kind, tests } = props;
  const { usd_brl } = usePanel().config.llm;
  const [onlyFails, setOnlyFails] = useState(true);
  const decision = report.decision && DECISIONS[report.decision];
  const { task } = version;
  const { usage, agent } = report;
  const rows = report.items.filter((i) => !onlyFails || i.ok === false);

  const columns: Column<LabTestItem>[] = [
    {
      key: "item",
      label: kind.text_name,
      value: (i) => i.text,
      render: (i) => (
        <>
          <div className="cell-strong lab-answer" style={{ minWidth: 190 }}>
            {i.text}
          </div>
          {i.context && <div className={kind.context_required ? "lab-answer" : "cell-sub lab-answer"}>{i.context}</div>}
          <div className="cell-sub">
            <span className="mono">{i.id}</span> · {SUITES[i.suite].label}
          </div>
        </>
      ),
    },
    {
      key: "verdict",
      label: "Conferência",
      value: verdictOf,
      filter: "none",
      render: (i) =>
        i.ok === null ? (
          <span className="muted">Fora da nota</span>
        ) : (
          <>
            <VerdictBadge verdict={verdictOf(i)} />
            {i.critical && <div className="small lab-bad">impeditivo</div>}
          </>
        ),
    },
    {
      key: "expected",
      label: "Referência",
      value: (i) => i.expected.answer || i.expected.label,
      render: (i) => <VoteBadge vote={i.expected} task={task} />,
    },
    {
      key: "actual",
      label: "Resposta",
      value: (i) => i.predicted.answer || i.predicted.label,
      render: (i) => (
        <>
          <VoteBadge vote={i.predicted} task={task} />
          {i.predicted.sources && <div className="cell-sub">Fontes: {i.predicted.sources}</div>}
        </>
      ),
    },
    {
      key: "why",
      label: "Por quê",
      value: (i) => [...i.notes, i.detail].join(" "),
      className: "small text-2",
      render: (i) => (
        <>
          {/* A classe esperada e a obtida já estão nas colunas ao lado. */}
          {i.notes
            .filter((n) => !n.startsWith("esperado "))
            .map((n) => (
              <div key={n}>{n}</div>
            ))}
          {i.detail && <div className="muted">{i.detail}</div>}
        </>
      ),
    },
  ];

  return (
    <section className="stack" style={{ gap: 18 }} aria-live="polite">
      <div className={`lab-decision-banner ${decision?.cls ?? ""}`}>
        <span className="mark" aria-hidden>
          {decision?.icon ?? "i"}
        </span>
        <div>
          <h3>{decision?.label ?? "Resultado em desenvolvimento: orienta ajustes, não decide"}</h3>
          {report.reasons.map((r) => (
            <p key={r}>{r}</p>
          ))}
          {report.cases_needed != null && (
            <p>
              Mantido esse acerto, cerca de <b>{report.cases_needed} casos</b> independentes no núcleo bastariam.
            </p>
          )}
          <p className="small muted">
            {report.system} · {report.version} · {SPLITS[report.split].label} · {dateTime(report.executed_at)}
          </p>
        </div>
      </div>

      <div className="grid grid-2">
        {(Object.keys(SUITES) as LabSuite[]).map((suite) => (
          <SuiteCard key={suite} suite={suite} report={report} version={version} kind={kind} />
        ))}
      </div>

      <div className="kpis lab-stats">
        <Stat label="Erros impeditivos" value={int(report.critical_errors)} sub={`${kind.critical_rule} Limite: ${task.max_critical_errors}.`} />
        {report.abstained_total > 0 && (
          <Stat
            label="Respondeu em caso de abstenção"
            value={`${report.abstained_accepted} de ${report.abstained_total}`}
            sub="fora da nota"
          />
        )}
        <Stat label="Erros técnicos" value={int(report.technical_errors)} sub="contam como erro no acerto" />
        {usage && (
          <>
            <Stat label="Custo" value={usage.cost_usd == null ? "—" : money(usage.cost_usd, usd_brl)} sub={usage.cost_usd == null ? "modelo sem preço configurado" : tokens(usage)} />
            <Stat label="Tempo por chamada" value={duration(usage.latency_ms)} sub="média, sem contar o cache" />
          </>
        )}
      </div>

      {agent && (
        <details>
          <summary>O agente como estava neste teste</summary>
          <dl className="kv">
            <dt>Modelo</dt>
            <dd className="mono">{agent.model}</dd>
            <dt>Exemplos da memória</dt>
            <dd>{agent.examples}</dd>
            <dt>Rubrica enviada</dt>
            <dd>{agent.use_rubric ? "sim" : "não"}</dd>
            {report.judge_model && (
              <>
                <dt>LLM juiz</dt>
                <dd className="mono">{report.judge_model}</dd>
              </>
            )}
            <dt>Instruções</dt>
            <dd className="lab-answer">{agent.instructions}</dd>
          </dl>
        </details>
      )}

      {tests.length > 1 && <Comparison report={report} kind={kind} topK={task.top_k} tests={tests} onSelect={props.onSelect} />}

      <div className="row">
        <h3>Caso a caso</h3>
        <span className="spacer" />
        <label className="check">
          <input type="checkbox" checked={onlyFails} onChange={(e) => setOnlyFails(e.target.checked)} />
          Só o que não confere
        </label>
      </div>
      <DataTable label="Resultado do teste" rows={rows} columns={columns} rowKey={(i) => i.id} empty="Todos os casos pontuáveis conferem." />
    </section>
  );
}
