import { useEffect, useRef } from "react";
import { usePanel } from "../context";
import { duration, money, num, OUTCOMES, outcomeOf } from "../format";
import type { BatchJob, JobItem } from "../types";
import { OutcomeBadge, Spinner, VerdictBadge } from "./ui";

const STATE_LABEL: Record<JobItem["state"], string> = {
  pending: "Na fila",
  running: "Analisando…",
  done: "Concluído",
};

const JOB_STATUS: Record<BatchJob["status"], string> = {
  running: "Em andamento",
  done: "Concluído",
  cancelled: "Interrompido",
  failed: "Falhou",
};

/**
 * Fila do lote em andamento: cada item aparece "na fila", "analisando" ou "concluído",
 * já com a classe predita, o candidato, a confiança e a conferência com o gabarito.
 * Mostra o progresso, o tempo, a estimativa do que falta e o custo parcial.
 *
 * @param job Estado do lote (atualizado periodicamente pela página).
 * @param onCancel Interrompe o lote (o item em análise termina; os seguintes não começam).
 */
export function BatchQueue({ job, onCancel }: { job: BatchJob; onCancel?: () => void }) {
  const { config } = usePanel();
  const list = useRef<HTMLOListElement>(null);
  const agentName = (name: string) => config.agents.find((a) => a.name === name)?.display_name ?? name;
  const running = job.status === "running";
  const current = job.items.find((i) => i.state === "running");
  const counts = job.items.reduce<Record<string, number>>((acc, i) => {
    if (i.state === "done" && i.status) {
      const o = outcomeOf(i.status, i.candidate_type ?? null);
      acc[o] = (acc[o] ?? 0) + 1;
    }
    return acc;
  }, {});
  const pctDone = job.total ? (job.done / job.total) * 100 : 0;

  // Mantém o item em análise visível dentro da lista.
  useEffect(() => {
    if (!current || !list.current) return;
    list.current.querySelector(`[data-pos="${current.position}"]`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [current?.position]);

  return (
    <section className="card stack" aria-live="polite">
      <div className="card-head" style={{ marginBottom: 0 }}>
        <div>
          <h3>
            {running && <Spinner />} Fila do lote · {JOB_STATUS[job.status]}
          </h3>
          <p>
            {job.done} de {job.total} itens analisados · {duration(job.elapsed_ms)}
            {running && job.eta_ms != null && ` · faltam ~${duration(job.eta_ms)}`} · custo até agora{" "}
            <b>{money({ usd: job.cost_usd })}</b>
          </p>
        </div>
        {running && onCancel && (
          <button className="btn btn-sm" onClick={onCancel} title="O item em análise termina; os seguintes não começam">
            ■ Interromper
          </button>
        )}
      </div>

      <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={job.total} aria-valuenow={job.done}>
        <div className="progress-fill" style={{ width: `${pctDone}%` }} />
      </div>
      <div className="legend" style={{ marginTop: 0 }}>
        {Object.entries(counts).map(([o, n]) => (
          <span className="legend-item" key={o}>
            <span className="dot" style={{ background: OUTCOMES[o as keyof typeof OUTCOMES].color }} />
            {OUTCOMES[o as keyof typeof OUTCOMES].label} <b>{n}</b>
          </span>
        ))}
        {job.total - job.done > 0 && (
          <span className="legend-item">
            <span className="dot" style={{ background: "var(--surface-3)" }} />
            {running ? "Na fila / analisando" : "Não analisados"} <b>{job.total - job.done}</b>
          </span>
        )}
      </div>

      {job.error && <p className="small" style={{ color: "var(--critical)" }}>Falha: {job.error}</p>}

      <ol className="queue" ref={list}>
        {job.items.map((item) => (
          <li key={item.position} data-pos={item.position} className={`queue-item ${item.state}`}>
            <span className="queue-pos">{item.position}</span>
            <div style={{ minWidth: 0 }}>
              <div className="cell-strong">
                <span className="mono small muted">{item.item_id}</span> {item.item_name}
                {item.unit && <span className="muted small"> · {item.unit}</span>}
              </div>
              {item.state === "done" && (
                <div className="cell-sub">
                  {item.candidate ? `${item.candidate} · confiança ${num(item.score ?? null, 2)} · ` : ""}
                  {item.status === "ERROR" ? `${item.error_message ?? "erro técnico"} · ` : ""}
                  {(item.executed_agents ?? "")
                    .split(" > ")
                    .filter(Boolean)
                    .map(agentName)
                    .join(" › ")}{" "}
                  · {duration(item.latency_ms)}
                  {item.cost_usd ? ` · ${money({ usd: item.cost_usd })}` : ""}
                </div>
              )}
            </div>
            <div className="queue-status">
              {item.state === "done" && item.status ? (
                <>
                  <OutcomeBadge outcome={outcomeOf(item.status, item.candidate_type ?? null)} />
                  {item.verdict && <VerdictBadge verdict={item.verdict} />}
                </>
              ) : (
                <span className={`queue-state ${item.state}`}>
                  {item.state === "running" && <Spinner />} {running || item.state !== "pending" ? STATE_LABEL[item.state] : "Não analisado"}
                </span>
              )}
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}
