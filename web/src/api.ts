import { useCallback, useEffect, useState } from "react";
import type {
  BatchJob,
  BudgetItem,
  GoldenLabel,
  History,
  KnowledgeBase,
  KnowledgeBaseSummary,
  LabelInput,
  PanelConfig,
  RunParams,
  RunDiff,
  RunManifest,
  RunResult,
  SavedResults,
  SearchResult,
  TestItemResult,
} from "./types";
import { normalizeModel, selectedModel } from "./format";

/**
 * Chama a API do painel e devolve o JSON; erros HTTP viram `Error` com o `detail` da API.
 * @param path caminho depois de `/api` (ex.: "/config")
 * @param init opções do `fetch` (método, corpo...)
 */
async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api${path}`, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const body = await response.json();
      if (body?.detail) detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* corpo sem JSON */
    }
    throw new Error(detail);
  }
  return response.json() as Promise<T>;
}

/** POST com corpo JSON. */
const post = <T,>(path: string, body?: unknown) =>
  request<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });

/**
 * Converte os parâmetros do painel no corpo esperado pela API. O LLM só vai quando
 * difere do padrão do TOML: assim, sem troca, cada agente mantém o modelo do TOML.
 */
function runOptions(params: RunParams, config: PanelConfig) {
  const model = selectedModel(params);
  return {
    agent_order: params.agent_order,
    thresholds: params.thresholds,
    model: model === normalizeModel(config.llm.model, config.llm.default_provider) ? null : model,
  };
}

/** Rotas da API do painel. */
export const api = {
  config: () => request<PanelConfig>("/config"),
  dataset: () => request<{ path: string; items: BudgetItem[] }>("/dataset"),
  /** Uma execução do histórico (padrão: a mais recente). Só lê; não chama o modelo. */
  results: (runId?: string | null) =>
    request<SavedResults>(`/results${runId ? `?run_id=${encodeURIComponent(runId)}` : ""}`),
  history: () => request<History>("/history"),
  /** Leva ao histórico uma execução feita fora do painel (planilha .xlsx, CSV ou JSON, em base64). */
  importRun: (contentBase64: string, filename: string) =>
    post<RunManifest>("/history/import", { content_base64: contentBase64, filename }),
  /** Endereço do modelo de planilha (.xlsx) para a importação. */
  importTemplateUrl: "/api/history/import/template",
  compare: (runId: string, baselineId: string) =>
    request<RunDiff>(
      `/history/compare?run_id=${encodeURIComponent(runId)}&baseline_id=${encodeURIComponent(baselineId)}`,
    ),
  golden: () => request<{ path: string; labels: GoldenLabel[] }>("/golden"),
  knowledgeBases: () => request<KnowledgeBase[]>("/knowledge-bases"),
  rebuildKnowledgeBases: () => post<KnowledgeBaseSummary[]>("/knowledge-bases/rebuild"),
  search: (query: string, unit: string | null, topK = 5) =>
    post<SearchResult[]>("/search", { query, unit, top_k: topK }),
  testItem: (
    item: { item_name: string; unit: string | null; item_id: string | null; isolated?: boolean },
    params: RunParams,
    config: PanelConfig,
  ) =>
    post<TestItemResult>("/test-item", { ...item, ...runOptions(params, config) }),
  run: (params: RunParams, config: PanelConfig, body: { csv_text: string | null; save: boolean }) =>
    post<RunResult>("/runs", { ...runOptions(params, config), ...body }),
  /** Inicia o lote em segundo plano; a fila é acompanhada com `job`. */
  startJob: (params: RunParams, config: PanelConfig, body: { csv_text: string | null; save: boolean }) =>
    post<BatchJob>("/runs/jobs", { ...runOptions(params, config), ...body }),
  job: (jobId: string) => request<BatchJob>(`/runs/jobs/${encodeURIComponent(jobId)}`),
  latestJob: () => request<BatchJob | { status: "none" }>("/runs/jobs/latest"),
  cancelJob: (jobId: string) => post<BatchJob>(`/runs/jobs/${encodeURIComponent(jobId)}/cancel`),
  saveLabel: (itemId: string, label: LabelInput) =>
    request<GoldenLabel>(`/golden/${encodeURIComponent(itemId)}`, {
      method: "PUT",
      body: JSON.stringify(label),
    }),
  deleteLabel: (itemId: string) =>
    request<{ deleted: boolean }>(`/golden/${encodeURIComponent(itemId)}`, { method: "DELETE" }),
};

/**
 * Carrega dados da API com estado de carregamento/erro e função de recarga.
 * @param loader função que busca os dados
 * @param deps dependências que disparam nova carga quando mudam
 */
export function useApi<T>(loader: () => Promise<T>, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(loader, deps);

  const reload = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setData(await load());
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [load]);

  useEffect(() => {
    void reload();
  }, [reload]);

  return { data, error, loading, reload };
}
