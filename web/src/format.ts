import type { LabUsage, Verdict } from "./types";

const numberFmt = (digits: number) =>
  new Intl.NumberFormat("pt-BR", { minimumFractionDigits: digits, maximumFractionDigits: digits });

/** Número no padrão pt-BR com `digits` casas ("—" para nulo). */
export const num = (value: number | null | undefined, digits = 2) =>
  value == null || Number.isNaN(value) ? "—" : numberFmt(digits).format(value);

/** Fração 0–1 como porcentagem pt-BR ("—" para nulo). */
export const pct = (value: number | null | undefined, digits = 1) =>
  value == null ? "—" : `${numberFmt(digits).format(value * 100)}%`;

/** Inteiro com separador de milhar (tokens). */
export const int = (value: number | null | undefined) =>
  value == null ? "—" : new Intl.NumberFormat("pt-BR").format(value);

/** Quantidade com o nome no singular ou no plural. */
export const count = (n: number, one: string, many: string) => `${int(n)} ${n === 1 ? one : many}`;

/** Data e hora locais em formato curto. */
export const dateTime = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "medium" }) : "—";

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

/**
 * Custo em dólar (4 casas abaixo de US$ 1, para testes pequenos) e, com cotação, em reais.
 * @param usd valor em dólar; null quando o modelo não tem preço configurado
 * @param usdBrl reais por dólar (0 = só em dólar)
 */
export function money(usd: number | null | undefined, usdBrl = 0): string {
  if (usd == null) return "sem preço configurado";
  const text = `US$ ${num(usd, usd < 1 ? 4 : 2)}`;
  return usdBrl > 0 ? `${text} (R$ ${num(usd * usdBrl, 2)})` : text;
}

/** Tokens de entrada e saída, com a parte que veio do cache. */
export const tokens = (u: LabUsage) =>
  `${int(u.input_tokens)} de entrada, ${int(u.output_tokens)} de saída` +
  (u.cached ? ` · ${u.cached} de ${u.calls} respostas do cache` : "");

/** Duração legível: "850 ms", "2,1 s", "1 min 07 s". */
export function duration(ms: number | null | undefined): string {
  if (ms == null) return "—";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const s = ms / 1000;
  if (s < 60) return `${s.toLocaleString("pt-BR", { maximumFractionDigits: 1 })} s`;
  const m = Math.floor(s / 60);
  return `${m} min ${String(Math.round(s - m * 60)).padStart(2, "0")} s`;
}
