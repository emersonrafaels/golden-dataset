import { createContext, useContext } from "react";
import { normalizeModel, selectedModel, splitModel } from "./format";
import type { BudgetItem, CandidateType, GoldenLabel, KnowledgeBase, PanelConfig, RunParams } from "./types";

export type TabId = "overview" | "playground" | "batch" | "golden" | "kb";

/** Estado compartilhado entre as abas do painel. */
export interface PanelState {
  config: PanelConfig;
  knowledgeBases: KnowledgeBase[];
  /** Recarrega as KBs (após reconstruir). */
  reloadKnowledgeBases: () => Promise<void>;
  /** Nomes técnicos de cada catálogo, para sugerir o candidato esperado. */
  catalogNames: Record<CandidateType, string[]>;
  items: BudgetItem[];
  golden: Record<string, GoldenLabel>;
  reloadGolden: () => Promise<void>;
  params: RunParams;
  setParams: (params: RunParams) => void;
  /** Abre o playground com o item preenchido. */
  openInPlayground: (item: BudgetItem) => void;
  /** Item aberto no playground; `autorun` executa o teste (clique do usuário), sem ele só preenche. */
  playgroundItem: (BudgetItem & { autorun?: boolean }) | null;
  goTo: (tab: TabId) => void;
  /** Execução que a Visão geral deve abrir selecionada (consumida ao montar a aba). */
  focusRunId: string | null;
  /** Abre a Visão geral com uma execução do histórico selecionada. */
  openRunInOverview: (runId: string) => void;
  /** Limpa `focusRunId` depois de a Visão geral usá-lo. */
  clearFocusRun: () => void;
}

/** Contexto que distribui o `PanelState` para as abas. */
export const PanelContext = createContext<PanelState | null>(null);

/** Acesso ao estado do painel (só dentro do `PanelContext.Provider`). */
export function usePanel(): PanelState {
  const ctx = useContext(PanelContext);
  if (!ctx) throw new Error("usePanel fora do PanelContext");
  return ctx;
}

/** Parâmetros iguais aos do TOML? (para indicar quando há sobrescrita). */
export function isDefaultParams(params: RunParams, config: PanelConfig): boolean {
  const sameOrder = params.agent_order.join() === config.agent_order.join();
  const sameThr = config.agents.every((a) => params.thresholds[a.name] === a.threshold);
  const sameLlm = selectedModel(params) === normalizeModel(config.llm.model, config.llm.default_provider);
  return sameOrder && sameThr && sameLlm;
}

/** Parâmetros do TOML (ponto de partida e "Restaurar TOML"). */
export function defaultParams(config: PanelConfig): RunParams {
  return {
    agent_order: [...config.agent_order],
    thresholds: Object.fromEntries(config.agents.map((a) => [a.name, a.threshold])),
    ...splitModel(config.llm.model, config.llm.default_provider),
  };
}
