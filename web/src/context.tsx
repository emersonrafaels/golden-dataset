import { createContext, useContext } from "react";
import type { Agent, LabKind, PanelConfig } from "./types";

export type TabId = "home" | "lab" | "agents" | "tests";

/** O que uma aba deve abrir ao ser mostrada; vazio quando a pessoa só troca de aba. */
export interface Focus {
  /** aba Testes: versão, relatório e agente já escolhidos */
  version?: string;
  testId?: string;
  agentId?: string;
  /** aba Agentes: agente novo deste tipo */
  newAgentKind?: string;
}

/** Estado compartilhado entre as abas do painel. */
export interface PanelState {
  config: PanelConfig;
  /** tipos de caso, na ordem do servidor */
  kinds: LabKind[];
  agents: Agent[];
  /** Recarrega os agentes (após criar, editar ou excluir). */
  reloadAgents: () => Promise<void>;
  /** Troca de aba; `focus` diz o que ela deve abrir. */
  goTo: (tab: TabId, focus?: Focus) => void;
  /** O que a aba atual deve abrir (lido por ela ao montar). */
  focus: Focus;
  /** Passo do Golden Lab que o tour está mostrando; nulo fora dele. */
  tourLabStep: number | null;
}

/** Contexto que distribui o `PanelState` para as abas. */
export const PanelContext = createContext<PanelState | null>(null);

/** Acesso ao estado do painel (só dentro do `PanelContext.Provider`). */
export function usePanel(): PanelState {
  const ctx = useContext(PanelContext);
  if (!ctx) throw new Error("usePanel fora do PanelContext");
  return ctx;
}
