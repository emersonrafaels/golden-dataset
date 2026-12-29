import { useCallback, useEffect, useState } from "react";
import type {
  Agent,
  LabAudit,
  LabDraft,
  LabKind,
  LabKit,
  LabKitRun,
  LabSplit,
  LabTestReport,
  LabVersion,
  LabVersionSummary,
  PanelConfig,
  PromptPreview,
  TestJob,
  TestSummary,
  TryRequest,
  TryResult,
} from "./types";

/**
 * Chama a API do painel e devolve o JSON; erros HTTP viram `Error` com o `detail` da API.
 * @param path caminho depois de `/api` (ex.: "/config")
 * @param init opções do `fetch` (método, corpo...)
 */
async function request<T>(path: string, init?: RequestInit): Promise<T> {
  return (await send(path, init)).json() as Promise<T>;
}

/** Como `request`, mas devolve a resposta sem ler o corpo (ex.: um arquivo). */
async function send(path: string, init?: RequestInit): Promise<Response> {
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
  return response;
}

/** POST com corpo JSON. */
const post = <T,>(path: string, body?: unknown) =>
  request<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });

const versionPath = (name: string) => `/golden-lab/versions/${encodeURIComponent(name)}`;

/** Rotas da API do painel. */
export const api = {
  config: () => request<PanelConfig>("/config"),
  /** Agentes: criar, editar e experimentar num caso avulso. */
  agents: {
    all: () => request<Agent[]>("/agents"),
    /** Cria (sem `id`) ou substitui o agente. */
    save: (agent: Agent) =>
      agent.id
        ? request<Agent>(`/agents/${encodeURIComponent(agent.id)}`, { method: "PUT", body: JSON.stringify(agent) })
        : post<Agent>("/agents", agent),
    delete: (id: string) => request<{ deleted: boolean }>(`/agents/${encodeURIComponent(id)}`, { method: "DELETE" }),
    /** O que o modelo receberia; não chama o modelo. */
    preview: (body: TryRequest) => post<PromptPreview>("/agents/preview", body),
    /** Responde um caso avulso; chama o modelo. */
    try: (body: TryRequest) => post<TryResult>("/agents/try", body),
  },
  /** Golden Lab: rascunho auditado, versões congeladas e testes contra elas. */
  lab: {
    /** Tipos de caso: classes, textos de apoio e regra de avaliação. */
    kinds: () => request<LabKind[]>("/golden-lab/kinds"),
    example: (kind: string) => request<LabDraft>(`/golden-lab/example?kind=${encodeURIComponent(kind)}`),
    /** Saúde do rascunho; não grava nada. */
    audit: (draft: LabDraft) => post<LabAudit>("/golden-lab/audit", draft),
    /** Kit de scripts: comandos e código de cada passo. */
    scripts: () => request<LabKit>("/golden-lab/scripts"),
    /** Executa o script do passo com o rascunho, numa pasta temporária do servidor. */
    runScript: (step: number, draft: LabDraft) => post<LabKitRun>(`/golden-lab/scripts/${step}/run`, draft),
    /** Zip com os scripts e o rascunho nos arquivos que eles leem. */
    kit: async (draft: LabDraft) =>
      (await send("/golden-lab/kit", { method: "POST", body: JSON.stringify(draft) })).blob(),
    versions: () => request<LabVersionSummary[]>("/golden-lab/versions"),
    version: (name: string) => request<LabVersion>(versionPath(name)),
    freeze: (draft: LabDraft) => post<LabVersion>("/golden-lab/versions", draft),
    /** Testes de todas as versões, do mais recente ao mais antigo. */
    tests: () => request<TestSummary[]>("/golden-lab/tests"),
    /** Endereço do CSV com as entradas do conjunto, sem a referência. */
    inputsUrl: (name: string, split: LabSplit) => `/api${versionPath(name)}/inputs?split=${split}`,
    /** Avalia as respostas de um sistema externo. */
    testAnswers: (name: string, split: LabSplit, system: string, csv_text: string) =>
      post<LabTestReport>(`${versionPath(name)}/answers`, { split, system, csv_text }),
    /** Linha de base, sem LLM. */
    testBaseline: (name: string, split: LabSplit) => post<LabTestReport>(`${versionPath(name)}/baseline`, { split }),
    /** Agente com LLM em segundo plano; o andamento é lido com `job`. */
    testAgent: (name: string, split: LabSplit, agent_id: string, judge_model: string | null) =>
      post<TestJob>(`${versionPath(name)}/agent-tests`, { split, agent_id, judge_model }),
    job: (id: string) => request<TestJob>(`/golden-lab/jobs/${encodeURIComponent(id)}`),
    latestJob: () => request<TestJob | { status: "none" }>("/golden-lab/jobs/latest"),
    cancelJob: (id: string) => post<TestJob>(`/golden-lab/jobs/${encodeURIComponent(id)}/cancel`),
  },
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
