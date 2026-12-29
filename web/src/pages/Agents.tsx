import { useEffect, useRef, useState } from "react";
import { api, useApi } from "../api";
import { VoteBadge } from "../components/lab/LabSteps";
import { ModelPicker } from "../components/ModelPicker";
import { Loading, Notice, Spinner } from "../components/ui";
import { usePanel } from "../context";
import { duration, money, normalizeModel, tokens } from "../format";
import type { Agent, LabCase, LabDraft, LabKind, PromptPreview, TryRequest, TryResult } from "../types";

const MAX_EXAMPLES = 10;
const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

const newAgent = (kind: LabKind, model: string): Agent => ({
  id: "",
  name: "",
  kind: kind.id,
  model,
  instructions: kind.prompt,
  examples: 3,
  use_rubric: false,
  updated_at: null,
});

/** Aba Agentes: cria e ajusta agentes, um por tarefa, e experimenta cada um num caso avulso. */
export function Agents() {
  const { agents, kinds, config, focus, goTo, reloadAgents } = usePanel();
  const model = normalizeModel(config.llm.model, config.llm.default_provider);
  const [agent, setAgent] = useState<Agent>(() => {
    const kind = kinds.find((k) => k.id === focus.newAgentKind);
    if (kind) return newAgent(kind, model);
    return agents.find((a) => a.id === focus.agentId) ?? agents[0] ?? newAgent(kinds[0], model);
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const name = useRef<HTMLInputElement>(null);

  const kind = kinds.find((k) => k.id === agent.kind) ?? kinds[0];
  const saved = agents.find((a) => a.id === agent.id);
  const reference = saved ?? { ...newAgent(kind, model), kind: agent.kind };
  const dirty = (["name", "kind", "model", "instructions", "examples", "use_rubric"] as const).some(
    (f) => agent[f] !== reference[f],
  );
  const complete = Boolean(agent.name.trim() && agent.instructions.trim() && !agent.model.endsWith(":"));
  const set = (patch: Partial<Agent>) => setAgent({ ...agent, ...patch });

  function open(next: Agent) {
    if (dirty && !confirm("Descartar as alterações que você ainda não salvou neste agente?")) return;
    setError(null);
    setAgent(next);
    if (!next.id) window.setTimeout(() => name.current?.focus());
  }

  function changeKind(next: LabKind) {
    // Instruções que ninguém editou acompanham a tarefa; as escritas pela pessoa ficam.
    const untouched = !agent.instructions.trim() || agent.instructions === kind.prompt;
    set({ kind: next.id, instructions: untouched ? next.prompt : agent.instructions });
  }

  async function attempt(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }

  const save = () =>
    attempt(async () => {
      const stored = await api.agents.save(agent);
      await reloadAgents();
      setAgent(stored);
    });

  function remove() {
    if (!confirm(`Excluir ${saved?.name}? Os testes já feitos continuam gravados, com a configuração que ele tinha.`)) return;
    void attempt(async () => {
      await api.agents.delete(agent.id);
      await reloadAgents();
      const rest = agents.filter((a) => a.id !== agent.id);
      setAgent(rest[0] ?? newAgent(kind, model));
    });
  }

  return (
    <div className="stack" style={{ gap: 20 }}>
      <div className="page-head">
        <div>
          <h2>Agentes</h2>
          <p>
            Um agente faz uma tarefa: tem um modelo, instruções e, se você quiser, exemplos. As classes, os rótulos e os
            documentos vêm do Golden Dataset em que ele é testado.
          </p>
        </div>
        <button className="btn btn-primary" onClick={() => open(newAgent(kind, model))}>
          Novo agente
        </button>
      </div>

      <div className="lab-layout">
        <nav className="agent-list" aria-label="Agentes salvos">
          {agents.map((a) => (
            <button key={a.id} aria-current={a.id === agent.id ? "true" : undefined} onClick={() => a.id !== agent.id && open(a)}>
              <b>{a.name}</b>
              <small>{kinds.find((k) => k.id === a.kind)?.name ?? a.kind}</small>
              <small className="mono">{a.model.split(":").slice(1).join(":")}</small>
            </button>
          ))}
          {agents.length === 0 && <p className="small muted">Nenhum agente salvo ainda. Preencha o primeiro ao lado.</p>}
        </nav>

        <div className="stack" style={{ gap: 20 }}>
          <form
            className="card stack"
            style={{ gap: 16 }}
            data-tour="agent-form"
            onSubmit={(e) => {
              e.preventDefault();
              if (complete) void save();
            }}
          >
            <div className="grid grid-2">
              <label className="field">
                Nome
                <input
                  ref={name}
                  className="input"
                  value={agent.name}
                  maxLength={80}
                  placeholder={`ex.: ${kind.name} v1`}
                  onChange={(e) => set({ name: e.target.value })}
                />
              </label>
              <label className="field">
                Tarefa
                <select
                  className="input"
                  value={agent.kind}
                  onChange={(e) => changeKind(kinds.find((k) => k.id === e.target.value) ?? kind)}
                >
                  {kinds.map((k) => (
                    <option key={k.id} value={k.id}>
                      {k.name}
                    </option>
                  ))}
                </select>
                <span className="small">{kind.summary}</span>
              </label>
            </div>
            <ModelPicker key={agent.id || "new"} value={agent.model} onChange={(m) => set({ model: m })} />
            <label className="field">
              Instruções
              <textarea
                className="input lab-text"
                rows={7}
                value={agent.instructions}
                onChange={(e) => set({ instructions: e.target.value })}
              />
              <span className="small">
                O papel, as regras de decisão e o que evitar. Não precisa listar as classes nem o formato da resposta: o painel
                acrescenta os dois.
              </span>
            </label>
            {agent.instructions !== kind.prompt && (
              <button type="button" className="btn btn-sm" style={{ justifySelf: "start" }} onClick={() => set({ instructions: kind.prompt })}>
                Voltar às instruções de partida
              </button>
            )}
            <div className="grid grid-2">
              <label className="field">
                Exemplos da memória por caso
                <input
                  className="input"
                  type="number"
                  min={0}
                  max={MAX_EXAMPLES}
                  value={agent.examples}
                  onChange={(e) => set({ examples: Math.min(MAX_EXAMPLES, Math.max(0, Math.floor(Number(e.target.value) || 0))) })}
                />
                <span className="small">Os casos já resolvidos mais parecidos com o que ele vai responder. 0 desliga.</span>
              </label>
              <label className="check" style={{ alignSelf: "center" }}>
                <input type="checkbox" checked={agent.use_rubric} onChange={(e) => set({ use_rubric: e.target.checked })} />
                <span>
                  Enviar também a rubrica do Golden Dataset
                  <br />
                  <span className="small muted">Mede o agente com as mesmas regras que os revisores leram.</span>
                </span>
              </label>
            </div>
            {error && <Notice kind="error">{error}</Notice>}
            <div className="row">
              <button className="btn btn-primary" disabled={busy || !complete || (Boolean(saved) && !dirty)}>
                {busy && <Spinner />} {saved ? "Salvar alterações" : "Salvar agente"}
              </button>
              {saved && (
                <>
                  <button type="button" className="btn" disabled={dirty} onClick={() => goTo("tests", { agentId: saved.id })}>
                    Testar num Golden Dataset
                  </button>
                  <span className="spacer" />
                  <button
                    type="button"
                    className="btn btn-ghost"
                    onClick={() => open({ ...agent, id: "", name: `${agent.name} (cópia)`.slice(0, 80) })}
                  >
                    Duplicar
                  </button>
                  <button type="button" className="btn btn-ghost btn-danger" disabled={busy} onClick={remove}>
                    Excluir
                  </button>
                </>
              )}
            </div>
            {saved && dirty && <p className="small muted">Há alterações não salvas. Os testes usam a versão salva.</p>}
          </form>

          <TryCase key={kind.id} agent={agent} kind={kind} ready={complete} />
        </div>
      </div>
    </div>
  );
}

/** Referência de um caso: a decisão ou o voto em que os dois revisores concordaram. */
const agreed = (c: LabCase) =>
  c.adjudication ?? (c.votes[0] && JSON.stringify(c.votes[0]) === JSON.stringify(c.votes[1]) ? c.votes[0] : null);

/** Um caso avulso: mostra o prompt sem custo ou chama o modelo. */
function TryCase({ agent, kind, ready }: { agent: Agent; kind: LabKind; ready: boolean }) {
  const { usd_brl } = usePanel().config.llm;
  const versions = useApi(() => api.lab.versions());
  const [version, setVersion] = useState("");
  const [source, setSource] = useState<LabDraft | null>(null);
  const [picked, setPicked] = useState("");
  const [text, setText] = useState("");
  const [context, setContext] = useState("");
  const [busy, setBusy] = useState<"preview" | "try" | null>(null);
  const [preview, setPreview] = useState<PromptPreview | null>(null);
  const [answer, setAnswer] = useState<TryResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  // As classes e a base de apoio vêm do dataset escolhido ou, sem nenhum, do exemplo da tarefa.
  useEffect(() => {
    let current = true;
    setSource(null);
    setPicked("");
    (version ? api.lab.version(version) : api.lab.example(kind.id)).then(
      (loaded) => current && setSource(loaded),
      (e) => current && setError(message(e)),
    );
    return () => {
      current = false;
    };
  }, [version, kind.id]);

  const clear = () => {
    setPreview(null);
    setAnswer(null);
    setError(null);
  };
  function pick(id: string) {
    const found = source?.cases.find((c) => c.id === id);
    setPicked(id);
    clear();
    if (!found) return;
    setText(found.text);
    setContext(found.context ?? "");
  }

  async function run(what: "preview" | "try") {
    setBusy(what);
    clear();
    const body: TryRequest = { agent: { ...agent, name: agent.name.trim() || kind.name }, version: version || null, text, context };
    try {
      if (what === "preview") setPreview(await api.agents.preview(body));
      else setAnswer(await api.agents.try(body));
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(null);
    }
  }

  const chosen = source?.cases.find((c) => c.id === picked);
  const reference = chosen && chosen.text === text ? agreed(chosen) : null;
  const filled = Boolean(text.trim() && (context.trim() || !kind.context_required));
  const runnable = filled && Boolean(agent.instructions.trim()) && !agent.model.endsWith(":") && busy === null;

  return (
    <section className="card stack" style={{ gap: 16 }} data-tour="agent-try" aria-label="Experimentar em um caso">
      <div>
        <h3>Experimente em um caso</h3>
        <p className="small muted">Usa o agente como está acima, mesmo sem salvar. Serve para ajustar; quem mede é o teste.</p>
      </div>
      <div className="grid grid-2">
        <label className="field">
          Classes e base de apoio de
          <select className="input" value={version} onChange={(e) => { setVersion(e.target.value); clear(); }}>
            <option value="">Exemplo de {kind.name}</option>
            {versions.data
              ?.filter((v) => !v.error && v.kind === kind.id)
              .map((v) => (
                <option key={v.version} value={v.version}>
                  {v.version} · {v.question}
                </option>
              ))}
          </select>
        </label>
        <label className="field">
          Preencher com um caso
          <select className="input" value={picked} disabled={!source} onChange={(e) => pick(e.target.value)}>
            <option value="">Escrever o meu</option>
            {source?.cases.map((c) => (
              <option key={c.id} value={c.id}>
                {c.id} · {c.text.slice(0, 80)}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          {kind.text_name}
          <textarea className="input lab-text" rows={4} value={text} onChange={(e) => setText(e.target.value)} />
        </label>
        <label className="field">
          {kind.context_name}
          {!kind.context_required && " (opcional)"}
          <textarea className="input lab-text" rows={4} value={context} onChange={(e) => setContext(e.target.value)} />
        </label>
      </div>
      <div className="row">
        <button className="btn btn-primary" disabled={!runnable} onClick={() => void run("try")}>
          {busy === "try" && <Spinner />} Responder (chama o modelo)
        </button>
        <button className="btn" disabled={!runnable} onClick={() => void run("preview")}>
          {busy === "preview" && <Spinner />} Ver o que seria enviado
        </button>
        {!ready && <span className="small muted">Falta completar o agente para salvar.</span>}
      </div>
      {!source && !error && <Loading what="dataset" />}
      {error && <Notice kind="error">{error}</Notice>}
      {answer && source && (
        <dl className="kv" aria-live="polite">
          <dt>Resposta</dt>
          <dd>
            <VoteBadge vote={answer} task={source.task} />
            {answer.sources && <div className="cell-sub">Fontes: {answer.sources}</div>}
          </dd>
          {reference && (
            <>
              <dt>Referência</dt>
              <dd>
                <VoteBadge vote={reference} task={source.task} />
              </dd>
            </>
          )}
          {answer.detail && (
            <>
              <dt>Justificativa</dt>
              <dd>{answer.detail}</dd>
            </>
          )}
          <dt>Consumo</dt>
          <dd>
            {tokens(answer.usage)} · {money(answer.usage.cost_usd, usd_brl)}
            {answer.usage.latency_ms != null && ` · ${duration(answer.usage.latency_ms)}`}
          </dd>
        </dl>
      )}
      {preview && (
        <div className="stack">
          <h4>Instruções (sistema)</h4>
          <pre className="block" tabIndex={0}>{preview.system}</pre>
          <h4>Caso (mensagem)</h4>
          <pre className="block" tabIndex={0}>{preview.user}</pre>
          <details>
            <summary>Formato exigido da resposta</summary>
            <pre className="block" tabIndex={0}>{JSON.stringify(preview.schema, null, 2)}</pre>
          </details>
        </div>
      )}
    </section>
  );
}
