import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { BatchQueue } from "../components/BatchQueue";
import { ConfusionMatrix, countOutcomes, EvaluationKpis, OutcomeBar, SectionTitle } from "../components/charts";
import { DiffTable } from "../components/DiffTable";
import { ImportRun } from "../components/ImportRun";
import { ResultsTable } from "../components/ResultsTable";
import { RunParamsEditor } from "../components/RunParamsEditor";
import { Notice, Spinner } from "../components/ui";
import { isDefaultParams, usePanel } from "../context";
import { int, money, outcomeOf, pct, selectedModel, shortId } from "../format";
import type { BatchJob, RunManifest, RunResult } from "../types";

/** Intervalo entre as consultas ao andamento do lote. */
const POLL_MS = 700;

type Source = "config" | "upload";

/**
 * Aba Executar lote: roda um novo teste do pipeline com os parâmetros escolhidos,
 * confere contra o gabarito, compara com a última execução e salva no histórico.
 */
export function Batch() {
  const { config, params, golden, items, goTo, openRunInOverview } = usePanel();
  // Última execução importada de arquivo (aviso com o atalho para a Visão geral).
  const [imported, setImported] = useState<RunManifest | null>(null);
  const [source, setSource] = useState<Source>("config");
  const [csvText, setCsvText] = useState("");
  const [fileName, setFileName] = useState<string | null>(null);
  const [save, setSave] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<RunResult | null>(null);
  const [job, setJob] = useState<BatchJob | null>(null);
  const [goldenAtRun, setGoldenAtRun] = useState(golden);
  const goldenChanged = result != null && goldenAtRun !== golden;
  const fileInput = useRef<HTMLInputElement>(null);
  const running = job?.status === "running";

  // Ao abrir a aba, retoma o lote em andamento (ou mostra o último que terminou).
  useEffect(() => {
    api
      .latestJob()
      .then((latest) => {
        if (latest.status === "none") return;
        const j = latest as BatchJob;
        setJob(j);
        if (j.result) setResult(j.result);
      })
      .catch(() => undefined);
  }, []);

  // Enquanto o lote roda, consulta o andamento e atualiza a fila.
  useEffect(() => {
    if (!job || job.status !== "running") return;
    const timer = window.setTimeout(async () => {
      try {
        const next = await api.job(job.job_id);
        setJob(next);
        if (next.status !== "running") {
          setResult(next.result);
          setGoldenAtRun(golden);
          if (next.status === "failed") setError(next.error ?? "o lote falhou");
        }
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    }, POLL_MS);
    return () => window.clearTimeout(timer);
  }, [job]);

  useEffect(() => {
    if (source === "upload") setSave(false);
  }, [source]);

  /** Executa o lote, com confirmação antes: cada item custa chamadas pagas ao LLM. */
  async function run() {
    const count = source === "upload" ? Math.max(0, csvText.trim().split("\n").length - 1) : items.length;
    const ok = confirm(
      `Executar ${count} itens com ${selectedModel(params)}? Cada item faz até ${params.agent_order.length} ` +
        "chamadas ao LLM (respostas iguais às anteriores vêm do cache, sem custo).",
    );
    if (!ok) return;
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      // O lote roda em segundo plano; a fila é atualizada pelo efeito de consulta acima.
      setJob(
        await api.startJob(params, config, {
          csv_text: source === "upload" ? csvText : null,
          save: source === "config" && save,
        }),
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function loadFile(file: File) {
    setFileName(file.name);
    setCsvText(await file.text());
  }

  const modified = !isDefaultParams(params, config);
  const thresholdByType = result
    ? Object.fromEntries(config.agents.map((a) => [a.candidate_type, result.thresholds[a.name]]))
    : {};

  return (
    <div className="stack" style={{ gap: 20 }}>
      <div className="page-head">
        <div>
          <h2>Executar lote</h2>
          <p>
            Rode um novo teste do pipeline sobre o dataset com o modelo, a ordem e os limiares escolhidos. O
            resultado é conferido contra o gabarito, comparado item a item com a última execução e salvo no
            histórico, que aparece na Visão geral. Execução feita fora do painel? Use <b>Importar execução</b>.
          </p>
        </div>
        <ImportRun onImported={setImported} />
      </div>

      {imported && (
        <Notice kind="good">
          <div className="row" style={{ gap: 10, justifyContent: "space-between" }}>
            <span>
              Execução <span className="mono">{shortId(imported.run_id)}</span> importada de{" "}
              <code>{imported.dataset}</code> ({imported.items} itens) e gravada no histórico.
            </span>
            <span className="row" style={{ gap: 6 }}>
              <button className="btn btn-sm btn-primary" onClick={() => openRunInOverview(imported.run_id)}>
                Ver na Visão geral
              </button>
              <button className="btn btn-sm btn-ghost" onClick={() => setImported(null)} aria-label="Fechar aviso">
                ✕
              </button>
            </span>
          </div>
        </Notice>
      )}

      <div className="split">
        <div className="stack" style={{ gap: 16 }}>
          <section className="card stack" data-tour="batch-dataset">
            <h3>Dataset</h3>
            <label className="check">
              <input type="radio" checked={source === "config"} onChange={() => setSource("config")} />
              <span>
                CSV configurado <code className="path">{config.paths.input_csv}</code>
              </span>
            </label>
            <label className="check">
              <input type="radio" checked={source === "upload"} onChange={() => setSource("upload")} />
              Outro CSV (enviar ou colar)
            </label>
            {source === "upload" && (
              <div className="stack">
                <div className="row">
                  <button className="btn btn-sm" onClick={() => fileInput.current?.click()}>
                    Escolher arquivo…
                  </button>
                  <span className="small muted">{fileName ?? "nenhum arquivo"}</span>
                  <input
                    ref={fileInput}
                    type="file"
                    accept=".csv,text/csv"
                    hidden
                    onChange={(e) => e.target.files?.[0] && void loadFile(e.target.files[0])}
                  />
                </div>
                <textarea
                  className="input"
                  value={csvText}
                  onChange={(e) => {
                    setCsvText(e.target.value);
                    setFileName(null);
                  }}
                  placeholder={"item_id,item_name,unit\nORC-100,Cabo UTP cat. 6,M"}
                />
                <p className="small muted">Colunas: item_id, item_name e, opcional, unit.</p>
              </div>
            )}
            <label className="check" title={source === "upload" ? "Só execuções do CSV configurado entram no histórico" : ""}>
              <input
                type="checkbox"
                checked={save}
                disabled={source === "upload"}
                onChange={(e) => setSave(e.target.checked)}
              />
              <span>
                Salvar no histórico (vira a última execução da Visão geral)
              </span>
            </label>
            {save && modified && (
              <Notice>
                Os parâmetros diferem do TOML: o histórico guarda o modelo e os limiares usados, mas{" "}
                <code>python main.py --run</code> usa os do TOML.
              </Notice>
            )}
            <button
              className="btn btn-primary"
              disabled={busy || running || !params.model || (source === "upload" && !csvText.trim())}
              onClick={() => void run()}
            >
              {busy || running ? <Spinner /> : "▶"} {running ? "Lote em andamento…" : "Executar lote"}
            </button>
          </section>
          <section className="card" data-tour="run-params">
            <RunParamsEditor />
          </section>
        </div>

        <div className="stack" style={{ gap: 16 }}>
          {error && <Notice kind="error">{error}</Notice>}
          {!result && !job && !error && <div className="card empty">Configure e clique em Executar lote.</div>}
          {job && (
            <BatchQueue
              job={job}
              onCancel={async () => {
                try {
                  setJob(await api.cancelJob(job.job_id));
                } catch (e) {
                  setError(e instanceof Error ? e.message : String(e));
                }
              }}
            />
          )}
          {job?.status === "cancelled" && (
            <Notice>Lote interrompido: o resultado abaixo traz só os itens analisados e não foi salvo no histórico.</Notice>
          )}
          {result && !running && (
            <>
              <div className="row small text-2">
                Execução <span className="mono">{shortId(result.run_id)}</span> · {result.source} · ordem{" "}
                {result.agent_order.map((n) => config.agents.find((a) => a.name === n)?.display_name ?? n).join(" › ")}
                {" · "}
                <span className="mono">
                  {[...new Set(Object.values(result.models))].join(", ")} · {int(result.metrics.input_tokens)} →{" "}
                  {int(result.metrics.output_tokens)} tokens
                </span>
                {" · "}
                <span title="Tokens de cada chamada × preço do modelo (config/settings.toml). Respostas do cache não custam.">
                  custo <b>{money(result.cost)}</b>
                  {result.cost.unpriced_models.length > 0 && (
                    <span className="muted"> (sem preço: {result.cost.unpriced_models.join(", ")})</span>
                  )}
                </span>
              </div>
              {result.saved_run && (
                <Notice kind="good">
                  <span>
                    ✓ Execução <span className="mono">{shortId(result.saved_run.run_id)}</span> salva no histórico.{" "}
                    <button className="btn btn-sm" onClick={() => goTo("overview")}>
                      Ver na Visão geral
                    </button>
                  </span>
                </Notice>
              )}
              {goldenChanged && (
                <Notice>O gabarito mudou desde esta execução. Execute de novo para reconferir.</Notice>
              )}
              <EvaluationKpis evaluation={result.evaluation} metrics={result.metrics} cost={result.cost} rows={result.rows} />
              <DiffCard result={result} />
              <SectionTitle
                title="Distribuição"
                hint="Onde a cascata encerrou cada item e como as classes preditas se comparam com as reais."
              />
              <div className="grid grid-2">
                <section className="card">
                  <div className="card-head">
                    <h3>Classes preditas</h3>
                  </div>
                  <OutcomeBar
                    counts={countOutcomes(result.rows.map((r) => outcomeOf(r.status, r.candidate_type)))}
                    total={result.rows.length}
                  />
                </section>
                <section className="card">
                  <div className="card-head">
                    <h3>Real × predito</h3>
                  </div>
                  <ConfusionMatrix evaluation={result.evaluation} />
                </section>
              </div>
              <ResultsTable rows={result.rows} evaluations={result.evaluation.items} thresholdByType={thresholdByType} />
            </>
          )}
        </div>
      </div>
    </div>
  );
}

/** Itens que mudaram em relação à última execução gravada (antes → agora). */
function DiffCard({ result }: { result: RunResult }) {
  const { diff } = result;
  if (!diff.available) {
    return <Notice>Não havia execução no histórico para comparar: esta é a primeira.</Notice>;
  }
  const changedOutcome = diff.changed.filter((c) => "status" in c.fields || "candidate_type" in c.fields).length;
  return (
    <section className="card stack">
      <div className="card-head" style={{ marginBottom: 0 }}>
        <div>
          <h3>Diferenças em relação à última execução</h3>
          <p>
            Linha de base <span className="mono">{shortId(diff.baseline_run_id)}</span> · {diff.changed.length} itens
            alterados ({changedOutcome} mudaram de classe predita, {pct(changedOutcome / Math.max(1, result.rows.length))}
            ){diff.new_items.length > 0 && ` · ${diff.new_items.length} itens novos`}
          </p>
        </div>
      </div>
      {diff.changed.length === 0 ? (
        <p className="small muted">Nenhuma mudança: os parâmetros produzem o mesmo resultado.</p>
      ) : (
        <DiffTable changed={diff.changed} rows={result.rows} beforeLabel="na última execução" afterLabel="agora" />
      )}
    </section>
  );
}
