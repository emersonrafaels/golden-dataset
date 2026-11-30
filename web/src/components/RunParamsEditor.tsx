import { defaultParams, isDefaultParams, usePanel } from "../context";
import { normalizeModel, num, OUTCOMES, selectedModel } from "../format";
import { ModelPicker } from "./ModelPicker";

/**
 * Parâmetros de uma execução de teste: provedor e modelo do LLM, ordem da cascata
 * (ativar/desativar e reordenar agentes) e limiar de cada agente.
 * Os valores valem só para os testes do painel; o TOML não é alterado.
 */
export function RunParamsEditor() {
  const { config, params, setParams } = usePanel();
  const byName = Object.fromEntries(config.agents.map((a) => [a.name, a]));
  const active = params.agent_order;
  const inactive = config.agents.map((a) => a.name).filter((n) => !active.includes(n));
  const modified = !isDefaultParams(params, config);
  const chosen = selectedModel(params);
  // Sem troca de LLM, cada agente mantém o modelo dele no TOML.
  const keepsToml = chosen === normalizeModel(config.llm.model, config.llm.default_provider);

  const move = (index: number, delta: number) => {
    const order = [...active];
    const target = index + delta;
    if (target < 0 || target >= order.length) return;
    [order[index], order[target]] = [order[target], order[index]];
    setParams({ ...params, agent_order: order });
  };
  const toggle = (name: string) => {
    const order = active.includes(name) ? active.filter((n) => n !== name) : [...active, name];
    if (order.length === 0) return; // a cascata precisa de ao menos um agente
    setParams({ ...params, agent_order: order });
  };
  const setThreshold = (name: string, value: number) => {
    if (Number.isNaN(value)) return;
    const clamped = Math.min(1, Math.max(0, value));
    setParams({ ...params, thresholds: { ...params.thresholds, [name]: clamped } });
  };

  return (
    <div className="stack">
      <div className="row">
        <h3>Parâmetros da execução</h3>
        <span className="spacer" />
        {modified ? (
          <button className="btn btn-sm btn-ghost" onClick={() => setParams(defaultParams(config))}>
            ↺ Restaurar TOML
          </button>
        ) : (
          <span className="pill">= settings.toml</span>
        )}
      </div>
      <p className="small muted">Valem só para os testes do painel; o TOML não é alterado.</p>

      <ModelPicker key={params.provider} />

      <div className="order-list">
        {[...active, ...inactive].map((name) => {
          const agent = byName[name];
          const index = active.indexOf(name);
          const on = index >= 0;
          const threshold = params.thresholds[name] ?? agent.threshold;
          return (
            <div key={name} className={`order-item${on ? "" : " off"}`}>
              <span className="order-num">{on ? index + 1 : "–"}</span>
              <div style={{ minWidth: 0 }}>
                <label className="check" style={{ fontWeight: 550 }}>
                  <input type="checkbox" checked={on} onChange={() => toggle(name)} disabled={on && active.length === 1} />
                  <span className="dot" style={{ background: OUTCOMES[agent.candidate_type].color }} />
                  {agent.display_name}
                </label>
                <div className="thr-row" style={{ marginTop: 4 }}>
                  <input
                    type="range"
                    min={0}
                    max={1}
                    step={0.01}
                    value={threshold}
                    onChange={(e) => setThreshold(name, Number(e.target.value))}
                    aria-label={`Limiar de ${agent.display_name}`}
                  />
                  <input
                    className="input"
                    type="number"
                    min={0}
                    max={1}
                    step={0.01}
                    value={threshold}
                    onChange={(e) => setThreshold(name, Number(e.target.value))}
                    aria-label={`Limiar de ${agent.display_name} (número)`}
                  />
                </div>
                <div className="small muted">
                  limiar {num(threshold, 2)}
                  {threshold !== agent.threshold && ` (TOML ${num(agent.threshold, 2)})`}
                  {" · "}
                  <span className="mono">{keepsToml ? agent.model : chosen}</span>
                </div>
              </div>
              <div style={{ display: "grid", gap: 2 }}>
                <button className="btn btn-sm btn-ghost icon-btn" disabled={!on || index === 0} onClick={() => move(index, -1)} aria-label="Subir">
                  ▲
                </button>
                <button
                  className="btn btn-sm btn-ghost icon-btn"
                  disabled={!on || index === active.length - 1}
                  onClick={() => move(index, 1)}
                  aria-label="Descer"
                >
                  ▼
                </button>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
