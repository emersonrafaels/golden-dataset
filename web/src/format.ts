import type { DecisionTrace, Outcome, Verdict } from "./types";

const numberFmt = (digits: number) =>
  new Intl.NumberFormat("pt-BR", { minimumFractionDigits: digits, maximumFractionDigits: digits });

/** Número no padrão pt-BR com `digits` casas ("—" para nulo). */
export const num = (value: number | null | undefined, digits = 2) =>
  value == null || Number.isNaN(value) ? "—" : numberFmt(digits).format(value);

/** Fração 0–1 como porcentagem pt-BR ("—" para nulo). */
export const pct = (value: number | null | undefined, digits = 1) =>
  value == null ? "—" : `${numberFmt(digits).format(value * 100)}%`;

/** Milissegundos com duas casas. */
export const ms = (value: number | null | undefined) => (value == null ? "—" : `${num(value, 2)} ms`);

/** Inteiro com separador de milhar (tokens). */
export const int = (value: number | null | undefined) =>
  value == null ? "—" : new Intl.NumberFormat("pt-BR").format(value);

/** Data e hora locais em formato curto. */
export const dateTime = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "medium" }) : "—";

/** Primeiros 8 caracteres de um id (execução, hash). */
export const shortId = (id: string | null | undefined) => (id ? id.slice(0, 8) : "—");

/** Classes de predição: cor categórica (catálogos), cinza neutro e status crítico. */
export const OUTCOMES: Record<Outcome, { label: string; color: string }> = {
  MATERIAL_BANCO: { label: "Material Banco", color: "var(--series-1)" },
  NLPU_PRICING: { label: "NLPU Pricing", color: "var(--series-2)" },
  LPU: { label: "LPU", color: "var(--series-3)" },
  NOT_FOUND: { label: "Não encontrado", color: "var(--neutral)" },
  ERROR: { label: "Erro técnico", color: "var(--critical)" },
};

export const OUTCOME_ORDER: Outcome[] = ["MATERIAL_BANCO", "NLPU_PRICING", "LPU", "NOT_FOUND", "ERROR"];

/** Conferência com o gabarito: rótulo, ícone e cor de status (sempre com ícone + texto). */
export const VERDICTS: Record<Verdict, { label: string; icon: string; color: string }> = {
  PASS: { label: "Confere", icon: "✓", color: "var(--good)" },
  FAIL: { label: "Diverge", icon: "✕", color: "var(--critical)" },
  ERROR: { label: "Erro", icon: "!", color: "var(--serious)" },
  UNLABELED: { label: "Sem gabarito", icon: "○", color: "var(--muted)" },
};

/** Separa "provedor:modelo" (sem prefixo, vale o provedor padrão). */
export function splitModel(model: string, defaultProvider: string): { provider: string; model: string } {
  const i = model.indexOf(":");
  return i < 0 ? { provider: defaultProvider, model } : { provider: model.slice(0, i), model: model.slice(i + 1) };
}

/** "provedor:modelo" com o prefixo explícito. */
export function normalizeModel(model: string, defaultProvider: string): string {
  const parts = splitModel(model, defaultProvider);
  return `${parts.provider}:${parts.model}`;
}

/** "provedor:modelo" escolhido nos parâmetros da execução. */
export const selectedModel = (params: { provider: string; model: string }) => `${params.provider}:${params.model.trim()}`;

/** Status da decisão em pt-BR (FOUND / NOT_FOUND / ERROR). */
export const STATUS_LABEL: Record<string, string> = {
  FOUND: "Encontrado",
  NOT_FOUND: "Não encontrado",
  ERROR: "Erro",
};

/** Predição resumida de uma linha: o catálogo quando encontrou candidato; senão, o status. */
export const outcomeOf = (status: string, candidateType: string | null): Outcome =>
  (status === "FOUND" && candidateType ? candidateType : status) as Outcome;

/** Lê o JSON de latência por agente gravado no CSV. */
export function parseLatencies(raw: string | null | undefined): Record<string, number> {
  return parseJson<Record<string, number>>(raw) ?? {};
}

/** Lê o JSON de rastro por agente gravado no CSV (modelo, tokens). */
export function parseTraces(raw: string | null | undefined): Record<string, DecisionTrace> {
  return parseJson<Record<string, DecisionTrace>>(raw) ?? {};
}

/** JSON de uma célula do CSV, ou null se vazio ou inválido. */
function parseJson<T>(raw: string | null | undefined): T | null {
  if (!raw) return null;
  try {
    return JSON.parse(raw) as T;
  } catch {
    return null;
  }
}

/** Texto curto do rastro: modelo efetivo, tokens e se veio do cache. */
export function traceLabel(trace: DecisionTrace | null | undefined): string {
  if (!trace) return "";
  // Resultados gravados antes da remoção do modo simulado não têm modelo.
  if (!trace.model && !trace.resolved_model) return "regras do mock (resultado antigo)";
  const model = trace.resolved_model || trace.model;
  const tokens = trace.cached ? "cache" : `${int(trace.input_tokens)} → ${int(trace.output_tokens)} tokens`;
  return `${model} · ${tokens}`;
}

/** Custo em dólar (4 casas abaixo de US$ 1, para lotes pequenos) e, se houver, em reais. */
export function money(cost: { usd: number; brl?: number | null } | null | undefined): string {
  if (!cost) return "—";
  const digits = cost.usd < 1 ? 4 : 2;
  const usd = `US$ ${cost.usd.toLocaleString("pt-BR", { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
  return cost.brl != null
    ? `${usd} (R$ ${cost.brl.toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 })})`
    : usd;
}

/** Duração legível: "850 ms", "2,1 s", "1 min 07 s". */
export function duration(ms: number | null | undefined): string {
  if (ms == null) return "—";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const s = ms / 1000;
  if (s < 60) return `${s.toLocaleString("pt-BR", { maximumFractionDigits: 1 })} s`;
  const m = Math.floor(s / 60);
  return `${m} min ${String(Math.round(s - m * 60)).padStart(2, "0")} s`;
}
