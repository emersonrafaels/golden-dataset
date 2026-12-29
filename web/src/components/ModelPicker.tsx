import { useId, useState } from "react";
import { usePanel } from "../context";
import { splitModel } from "../format";
import type { ProviderChoice } from "../types";
import { Notice } from "./ui";

/** Valor da opção "Outro…" no seletor de modelos. */
const OTHER = "__other__";

/**
 * Seletores de provedor e modelo de um LLM; o valor é "provedor:modelo".
 *
 * O modelo vem da lista sugerida do provedor (`[llm.providers.<nome>] models` no TOML)
 * ou, com "Outro…", é digitado pela pessoa. Provedores sem credencial aparecem
 * desabilitados, com as variáveis que faltam.
 */
export function ModelPicker(props: { value: string; onChange: (model: string) => void }) {
  const { config } = usePanel();
  const params = splitModel(props.value, config.llm.default_provider);
  const setParams = (next: { provider: string; model: string }) => props.onChange(`${next.provider}:${next.model}`);
  const providerId = useId();
  const modelId = useId();
  const { providers } = config.llm;
  const choice = providers.find((p) => p.id === params.provider);
  const suggested = choice?.models ?? [];
  // "Outro…" é escolha explícita: digitar um id que coincide com a lista não troca o campo.
  const [custom, setCustom] = useState(() => !suggested.includes(params.model));
  const typing = custom || suggested.length === 0;
  const price = choice?.pricing?.[params.model];

  const pickProvider = (id: string) => {
    const next = providers.find((p) => p.id === id);
    const first = next?.models[0] ?? "";
    setCustom(!first);
    setParams({ provider: id, model: first });
  };
  const pickModel = (value: string) => {
    if (value === OTHER) {
      setCustom(true);
      setParams({ ...params, model: "" });
    } else {
      setCustom(false);
      setParams({ ...params, model: value });
    }
  };

  return (
    <div className="stack" style={{ gap: 10 }}>
      <div className="grid" style={{ gridTemplateColumns: "minmax(0, 1fr) minmax(0, 1.3fr)", gap: 10 }}>
        <label className="field" htmlFor={providerId}>
          Provedor
          <select id={providerId} className="input" value={params.provider} onChange={(e) => pickProvider(e.target.value)}>
            {providers.map((p) => (
              <option key={p.id} value={p.id} disabled={p.missing_credentials.length > 0 && p.id !== params.provider}>
                {p.label}
                {p.missing_credentials.length > 0 ? " — sem credencial" : ""}
              </option>
            ))}
            {!choice && <option value={params.provider}>{params.provider}</option>}
          </select>
        </label>
        <label className="field" htmlFor={modelId}>
          Modelo
          {suggested.length > 0 && (
            <select id={typing ? undefined : modelId} className="input" value={typing ? OTHER : params.model} onChange={(e) => pickModel(e.target.value)}>
              {suggested.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
              <option value={OTHER}>Outro…</option>
            </select>
          )}
        </label>
      </div>
      {typing && (
        <label className="field">
          {suggested.length > 0 ? "Nome do modelo" : `Modelo (${choice?.label ?? params.provider})`}
          <input
            id={modelId}
            name="model"
            className="input mono"
            value={params.model}
            autoFocus={custom && suggested.length > 0}
            placeholder={hint(choice)}
            onChange={(e) => setParams({ ...params, model: e.target.value.trim() })}
          />
          <span className="small muted">
            {choice?.model_hint || "Id do modelo exatamente como o provedor o chama."} Vai como{" "}
            <code>
              {params.provider}:{params.model || "…"}
            </code>
            .
          </span>
        </label>
      )}
      {!params.model && <Notice kind="error">Informe o modelo.</Notice>}
      {choice && choice.missing_credentials.length > 0 && (
        <Notice kind="error">
          {choice.label} sem credencial: <code>{choice.missing_credentials.join(", ")}</code>. Preencha{" "}
          <code>config/.secrets.toml</code> ou escolha outro provedor.
        </Notice>
      )}
      <p className="small muted">
        {price
          ? `Preço: US$ ${price.input.toLocaleString("pt-BR")} por milhão de tokens de entrada e US$ ${price.output.toLocaleString("pt-BR")} de saída. `
          : params.model
            ? "Sem preço configurado para este modelo: o custo não será calculado. "
            : ""}
        Respostas iguais às anteriores vêm do cache e não são cobradas de novo.
      </p>
    </div>
  );
}

/** Texto de exemplo do campo de modelo digitado. */
function hint(choice: ProviderChoice | undefined): string {
  if (!choice) return "id do modelo";
  if (choice.id === "stackspot") return "ex.: 01J…(id do agente)";
  return choice.models[0] ? `ex.: ${choice.models[0]}` : "id do modelo";
}
