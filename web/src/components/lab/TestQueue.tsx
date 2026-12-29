import { useEffect, useRef } from "react";
import { duration } from "../../format";
import type { TestJob, TestJobItem } from "../../types";
import { Spinner, VerdictBadge } from "../ui";

const STATE_LABEL: Record<TestJobItem["state"], string> = {
  pending: "Na fila",
  running: "Respondendo…",
  done: "Concluído",
};

const JOB_STATUS: Record<TestJob["status"], string> = {
  running: "em andamento",
  done: "concluído",
  cancelled: "interrompido",
  failed: "falhou",
};

const verdictOf = (i: TestJobItem) => (i.error ? "ERROR" : i.ok ? "PASS" : "FAIL");

/**
 * Fila do teste em andamento: cada caso aparece na fila, em resposta ou concluído, já com a
 * resposta do agente e a conferência com a referência.
 *
 * @param job Estado do teste (atualizado periodicamente por quem o mostra).
 * @param onCancel Interrompe o teste (os casos em resposta terminam; os seguintes não começam).
 */
export function TestQueue({ job, onCancel }: { job: TestJob; onCancel: () => void }) {
  const list = useRef<HTMLOListElement>(null);
  const running = job.status === "running";
  const current = job.items.find((i) => i.state === "running")?.id;

  // Mantém o caso em resposta visível dentro da lista, sem rolar a página.
  useEffect(() => {
    const box = list.current;
    const item = current && box?.querySelector<HTMLElement>(`[data-id="${CSS.escape(current)}"]`);
    if (box && item) box.scrollTop = item.offsetTop - box.offsetTop - box.clientHeight / 2;
  }, [current]);

  return (
    <section className="lab-method" style={{ justifyItems: "stretch" }} aria-label="Teste em andamento">
      <div className="card-head" style={{ marginBottom: 0 }}>
        <div>
          <h3>
            {running && <Spinner />} {job.agent_name}: {JOB_STATUS[job.status]}
          </h3>
          <p className="small muted">
            {job.version} · {job.done} de {job.total} casos · {duration(job.elapsed_ms)}
            {running && job.eta_ms != null && ` · faltam cerca de ${duration(job.eta_ms)}`}
          </p>
        </div>
        {running && (
          <button className="btn btn-sm" onClick={onCancel} title="Os casos em resposta terminam; os seguintes não começam">
            Interromper
          </button>
        )}
      </div>
      <div
        className="progress"
        role="progressbar"
        aria-label="Casos respondidos"
        aria-valuemin={0}
        aria-valuemax={job.total}
        aria-valuenow={job.done}
      >
        <div className="progress-fill" style={{ width: `${job.total ? (job.done / job.total) * 100 : 0}%` }} />
      </div>
      <ol className="queue" ref={list}>
        {job.items.map((item, n) => (
          <li key={item.id} data-id={item.id} className={`queue-item ${item.state}`}>
            <span className="queue-pos">{n + 1}</span>
            <div style={{ minWidth: 0 }}>
              <div className="cell-strong lab-clip">{item.text}</div>
              <div className="cell-sub lab-clip">
                <span className="mono">{item.id}</span>
                {item.error ? ` · ${item.error}` : [item.label, item.answer].filter(Boolean).map((x) => ` · ${x}`)}
              </div>
            </div>
            <div className="queue-status">
              {item.state !== "done" ? (
                <span className={`queue-state ${item.state}`}>
                  {item.state === "running" && <Spinner />}{" "}
                  {running || item.state !== "pending" ? STATE_LABEL[item.state] : "Não respondido"}
                </span>
              ) : item.ok === null && !item.error ? (
                <span className="small muted">Fora da nota</span>
              ) : (
                <VerdictBadge verdict={verdictOf(item)} />
              )}
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}
