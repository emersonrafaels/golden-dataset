import { useCallback, useState, type ReactNode } from "react";
import { duration, int, money, num, OUTCOME_ORDER, OUTCOMES, pct } from "../format";
import type { Evaluation, Metrics, Outcome, ResultRow, RunCost } from "../types";
import { KPI_TITLE, KpiExplain, signed, type KpiKey } from "./KpiExplain";
import { Kpi, Modal, useTooltip } from "./ui";

/** Distribuição dos desfechos: barra segmentada + legenda com contagens. */
export function OutcomeBar({ counts, total }: { counts: Partial<Record<Outcome, number>>; total: number }) {
  const { bind, node } = useTooltip();
  const present = OUTCOME_ORDER.filter((o) => (counts[o] ?? 0) > 0);
  return (
    <div>
      <div className="stacked" role="img" aria-label="Distribuição das classes preditas">
        {present.map((o) => {
          const n = counts[o] ?? 0;
          return (
            <div
              key={o}
              style={{ flex: n, background: OUTCOMES[o].color }}
              {...bind(
                <>
                  <b>{OUTCOMES[o].label}</b>
                  <div>
                    {n} de {total} itens ({pct(n / total)})
                  </div>
                </>,
              )}
            />
          );
        })}
      </div>
      <div className="legend">
        {OUTCOME_ORDER.filter((o) => o !== "ERROR" || (counts.ERROR ?? 0) > 0).map((o) => (
          <span className="legend-item" key={o}>
            <span className="dot" style={{ background: OUTCOMES[o].color }} />
            {OUTCOMES[o].label} <b>{counts[o] ?? 0}</b>
          </span>
        ))}
      </div>
      {node}
    </div>
  );
}

/** Conta quantos itens caíram em cada desfecho. */
export function countOutcomes(outcomes: Outcome[]): Partial<Record<Outcome, number>> {
  const counts: Partial<Record<Outcome, number>> = {};
  for (const o of outcomes) counts[o] = (counts[o] ?? 0) + 1;
  return counts;
}

/** Matriz de confusão: rótulo (linhas) × predição (colunas), com rampa sequencial azul. */
export function ConfusionMatrix({ evaluation }: { evaluation: Evaluation }) {
  const { bind, node } = useTooltip();
  const rows = OUTCOME_ORDER.filter((o) => o !== "ERROR");
  const cols = OUTCOME_ORDER.filter((o) => o !== "ERROR" || evaluation.errors > 0);
  const max = Math.max(1, ...rows.flatMap((r) => cols.map((c) => evaluation.confusion[r]?.[c] ?? 0)));
  const step = (n: number) => (n === 0 ? 0 : Math.max(1, Math.ceil((n / max) * 5)));

  return (
    <div style={{ overflowX: "auto" }}>
      <table className="confusion">
        <thead>
          <tr>
            <th />
            <th colSpan={cols.length} className="axis-title" style={{ textAlign: "center" }}>
              Classe predita →
            </th>
          </tr>
          <tr>
            <th className="axis-title">Classe real ↓</th>
            {cols.map((c) => (
              <th key={c} style={{ textAlign: "center" }}>
                {OUTCOMES[c].label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r}>
              <th>{OUTCOMES[r].label}</th>
              {cols.map((c) => {
                const n = evaluation.confusion[r]?.[c] ?? 0;
                const s = step(n);
                return (
                  <td
                    key={c}
                    className={`cell${r === c ? " diag" : ""}`}
                    style={{ background: `var(--seq-${s})`, color: `var(--seq-ink-${s})` }}
                    {...bind(
                      <>
                        <div>
                          Real <b>{OUTCOMES[r].label}</b>
                        </div>
                        <div>
                          Predito <b>{OUTCOMES[c].label}</b>
                        </div>
                        <div>
                          {n} {n === 1 ? "item" : "itens"} {r === c ? "(predito igual ao real: acerto)" : "(divergência)"}
                        </div>
                      </>,
                    )}
                  >
                    {n}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="small muted" style={{ marginTop: 8 }}>
        Diagonal contornada = predito igual ao real (acertos). Só entram itens com gabarito.
      </p>
      {node}
    </div>
  );
}

/**
 * KPIs de qualidade (gabarito) + operacionais. Cada card abre um modal com o cálculo
 * feito e os itens que acertaram, erraram ou ficaram fora da conta.
 */
export function EvaluationKpis({
  evaluation,
  metrics,
  cost,
  rows,
}: {
  evaluation: Evaluation;
  metrics: Metrics;
  cost?: RunCost;
  rows: ResultRow[];
}) {
  const [open, setOpen] = useState<KpiKey | null>(null);
  const close = useCallback(() => setOpen(null), []);
  const coverage = `${evaluation.labeled} de ${evaluation.total_results} itens com gabarito`;
  const click = (key: KpiKey) => () => setOpen(key);
  const accuracySub = evaluation.labeled
    ? `${evaluation.passed} confere · ${evaluation.failed} diverge · ${evaluation.errors} erro` +
      (evaluation.labeled < evaluation.total_results ? ` · ${coverage}` : "")
    : coverage;
  return (
    <div className="kpi-groups" data-tour="overview-kpis">
      {open && (
        <Modal title={KPI_TITLE[open]} onClose={close}>
          <KpiExplain kpi={open} evaluation={evaluation} metrics={metrics} rows={rows} />
        </Modal>
      )}

      <KpiGroup title="Classe" hint="O pipeline escolheu o catálogo certo (ou disse corretamente que não há equivalente)? O candidato não entra nestas contas.">
        <Kpi
          onClick={click("class")}
          label="Acerto de classe"
          value={pct(evaluation.type_accuracy)}
          sub="classe predita igual à real"
        />
        <Kpi
          onClick={click("precision")}
          label="Precisão"
          value={pct(evaluation.found_precision)}
          sub="dos que o pipeline encontrou, quantos na classe certa"
        />
        <Kpi
          onClick={click("recall")}
          label="Recall"
          value={pct(evaluation.found_recall)}
          sub="dos que deviam ser encontrados, quantos foram, na classe certa"
        />
        <Kpi onClick={click("f1")} label="F1" value={pct(evaluation.f1)} sub="equilíbrio entre Precisão e Recall" />
        <Kpi
          onClick={click("specificity")}
          label="Especificidade"
          value={pct(evaluation.specificity)}
          sub="dos itens sem equivalente, quantos o pipeline não casou"
        />
      </KpiGroup>

      <KpiGroup title="Candidato" hint="Dentro do catálogo, o pipeline escolheu o item certo? A Acurácia é o resultado final: classe e candidato certos.">
        <Kpi highlight onClick={click("accuracy")} label="Acurácia" value={pct(evaluation.accuracy)} sub={accuracySub} />
        <Kpi
          onClick={click("candidate")}
          label="Acerto de candidato"
          value={pct(evaluation.candidate_accuracy)}
          sub="só itens com candidato no gabarito"
        />
        <Kpi
          onClick={click("calibration")}
          label="Calibração da confiança"
          value={
            evaluation.mean_score_passed != null && evaluation.mean_score_failed != null
              ? signed(evaluation.mean_score_passed - evaluation.mean_score_failed)
              : "—"
          }
          sub={
            evaluation.mean_score_failed == null
              ? `sem erros para comparar · acertos ${num(evaluation.mean_score_passed, 2)}`
              : `acertos ${num(evaluation.mean_score_passed, 2)} · erros ${num(evaluation.mean_score_failed, 2)}`
          }
        />
      </KpiGroup>

      <KpiGroup title="Operação" hint="Quanto a execução levou e custou.">
        <Kpi
          onClick={click("time")}
          label="Tempo por item"
          value={duration(metrics.p95_latency_ms)}
          sub={`95% dos itens levaram até isso · média ${duration(metrics.mean_latency_ms)}`}
        />
        {metrics.input_tokens + metrics.output_tokens > 0 && (
          <Kpi
            onClick={click("tokens")}
            label="Tokens do LLM"
            value={int(metrics.input_tokens + metrics.output_tokens)}
            sub={`${int(metrics.input_tokens)} entrada · ${int(metrics.output_tokens)} saída`}
          />
        )}
        {cost && (
          <Kpi
            label="Custo estimado"
            value={money(cost)}
            sub={
              cost.unpriced_models.length
                ? `sem preço configurado: ${cost.unpriced_models.join(", ")}`
                : "tokens × preço do modelo · cache não custa"
            }
          />
        )}
      </KpiGroup>
    </div>
  );
}

/** Título de seção no estilo dos grupos de métricas: nome curto + uma linha de explicação. */
export function SectionTitle({ title, hint }: { title: string; hint: string }) {
  return (
    <div className="kpi-group-head">
      <h4>{title}</h4>
      <span>{hint}</span>
    </div>
  );
}

/** Grupo de cards com título e uma linha explicando o que o grupo mede. */
function KpiGroup({ title, hint, children }: { title: string; hint: string; children: ReactNode }) {
  return (
    <section className="kpi-group" aria-label={`Métricas: ${title}`}>
      <SectionTitle title={title} hint={hint} />
      <div className="kpis">{children}</div>
    </section>
  );
}
