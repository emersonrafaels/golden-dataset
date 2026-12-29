import { useCallback, useEffect, useState } from "react";
import { api } from "../../api";
import { usePanel } from "../../context";
import { count as plural, dateTime } from "../../format";
import type { LabDraft, LabKind, LabSplit, LabVersion, LabVersionSummary, TestJob } from "../../types";
import { ModelPicker } from "../ModelPicker";
import { Loading, Notice, Spinner } from "../ui";
import { classesOf, SPLITS } from "./labMeta";
import { TestQueue } from "./TestQueue";
import { TestReport } from "./TestReport";

const POLL_MS = 700;
/** A partir de quantos testes no holdout o painel avisa que ele está virando validação. */
const HOLDOUT_WARNING = 3;

const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** Lê um CSV em UTF-8 ou no padrão antigo do Windows, como o Excel costuma salvar. */
async function readText(file: File): Promise<string> {
  const bytes = await file.arrayBuffer();
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    return new TextDecoder("windows-1252").decode(bytes);
  }
}

/**
 * Escolhe um Golden Dataset congelado, roda um agente (ou outro sistema) contra ele e mostra as
 * métricas. Usado na aba Testes e no passo 7 do Golden Lab.
 *
 * @param version Versão aberta; nula abre a mais recente.
 * @param testId Relatório a abrir primeiro.
 * @param agentId Agente já escolhido.
 */
export function LabTest(props: {
  version: string | null;
  onVersion: (v: string) => void;
  onDerive: (draft: LabDraft) => void;
  testId?: string;
  agentId?: string;
}) {
  const { kinds, agents } = usePanel();
  const [versions, setVersions] = useState<LabVersionSummary[] | null>(null);
  const [current, setCurrent] = useState<LabVersion | null>(null);
  const [split, setSplit] = useState<LabSplit>("holdout");
  const [selected, setSelected] = useState<string | null>(props.testId ?? null);
  const [job, setJob] = useState<TestJob | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Sem versão pedida, abre a mais recente que sirva para o agente escolhido.
  const wanted = agents.find((a) => a.id === props.agentId)?.kind;
  const usable = versions?.filter((v) => !v.error) ?? [];
  const name = props.version ?? (usable.find((v) => v.kind === wanted) ?? usable[0])?.version ?? null;

  useEffect(() => {
    api.lab.versions().then(setVersions).catch((e) => setError(message(e)));
    // Um teste iniciado antes de sair da tela continua no servidor: volta a acompanhá-lo.
    api.lab
      .latestJob()
      .then((latest) => latest.status === "running" && setJob(latest))
      .catch(() => {});
  }, []);

  const load = useCallback(async (version: string) => {
    try {
      const loaded = await api.lab.version(version);
      setCurrent(loaded);
      return loaded;
    } catch (e) {
      setCurrent(null);
      setError(message(e));
      return null;
    }
  }, []);

  const { testId } = props;
  useEffect(() => {
    setSelected(testId ?? null);
    setError(null);
    if (!name) return;
    void load(name).then((loaded) => {
      const opened = loaded?.tests.find((t) => t.test_id === testId);
      if (opened) setSplit(opened.split);
    });
  }, [name, testId, load]);

  const { onVersion } = props;
  useEffect(() => {
    if (!job || job.status !== "running") return;
    const timer = window.setTimeout(async () => {
      try {
        const next = await api.lab.job(job.job_id);
        setJob(next);
        if (next.status === "failed") setError(next.error ?? "o teste falhou");
        if (next.status === "done" && next.report) {
          onVersion(next.version);
          await load(next.version);
          setSplit(next.split);
          setSelected(next.report.test_id);
        }
      } catch (e) {
        setError(message(e));
        setJob({ ...job }); // tenta de novo: o teste segue no servidor
      }
    }, POLL_MS);
    return () => window.clearTimeout(timer);
  }, [job, load, onVersion]);

  /** Roda uma ação que devolve um relatório pronto e o abre. */
  async function run(action: (version: LabVersion) => Promise<{ test_id: string } | void>) {
    if (!current) return;
    setBusy(true);
    setError(null);
    try {
      const report = await action(current);
      if (report) {
        await load(current.version);
        setSelected(report.test_id);
      }
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }

  if (!versions) return error ? <Notice kind="error">{error}</Notice> : <Loading what="versões" />;
  if (versions.length === 0)
    return (
      <p className="empty" data-tour="lab-test">
        Ainda não há Golden Dataset congelado. Conclua o passo 6 do Golden Lab para testar.
      </p>
    );

  const kind = kinds.find((k) => k.id === current?.task.kind);
  const running = job?.status === "running";
  const tests = current?.tests.filter((t) => t.split === split) ?? [];
  const shown = tests.find((t) => t.test_id === selected) ?? tests[0] ?? null;
  const count = (s: LabSplit) => current?.cases.filter((c) => c.split === s).length ?? 0;
  const disabled = busy || running;

  return (
    <div className="stack" style={{ gap: 20 }}>
      <div className="row" style={{ alignItems: "flex-end", gap: 12 }}>
        <label className="field" style={{ minWidth: 260 }}>
          Golden Dataset
          <select className="input" value={name ?? ""} onChange={(e) => props.onVersion(e.target.value)}>
            {versions.map((v) => (
              <option key={v.version} value={v.version} disabled={v.error !== null}>
                {v.version} ·{" "}
                {v.error
                  ? "alterada depois de congelada"
                  : `${kinds.find((k) => k.id === v.kind)?.name ?? v.kind} · ${v.cases} casos`}
              </option>
            ))}
          </select>
        </label>
        <div className="chips" role="group" aria-label="Conjunto testado">
          {(["holdout", "dev"] as const).map((s) => (
            <button key={s} className="chip" aria-pressed={split === s} disabled={running} onClick={() => setSplit(s)}>
              {SPLITS[s].label} <span className="count">{count(s)}</span>
            </button>
          ))}
        </div>
        <span className="spacer" />
        {current && (
          <button
            className="btn"
            onClick={() => props.onDerive({ task: current.task, cases: current.cases, corpus: current.corpus })}
          >
            Criar nova versão a partir desta
          </button>
        )}
      </div>
      {current && kind && (
        <div className="stack" style={{ gap: 4 }}>
          <p className="lab-lead">
            <b>{current.task.question}</b>
          </p>
          <p className="small muted">
            {kind.name} · congelado em {dateTime(current.frozen_at)} · <code>{current.path}</code> · SHA-256{" "}
            <span className="mono">{current.sha256.slice(0, 12)}</span>
          </p>
        </div>
      )}
      {split === "holdout" && tests.length >= HOLDOUT_WARNING && (
        <Notice>
          Este holdout já foi usado em {tests.length} testes. Consultado a cada ajuste, ele vira validação: ajuste em
          desenvolvimento e reserve casos novos para a decisão final.
        </Notice>
      )}
      {error && <Notice kind="error">{error}</Notice>}

      <div data-tour="lab-test">
        {current && kind && (
          <div className="lab-methods">
            <AgentRun
              key={current.version}
              version={current}
              kind={kind}
              cases={count(split)}
              agentId={props.agentId}
              running={running}
              disabled={disabled}
              onRun={(agent, judge) =>
                void run(async (v) => setJob(await api.lab.testAgent(v.version, split, agent, judge)))
              }
            />
            <div className="stack" style={{ gap: 14, alignContent: "start" }}>
              <section className="lab-method">
                <h3>Linha de base</h3>
                <p>{BASELINES[kind.id] ?? BASELINES.search} Sem LLM e sem custo: é o piso que o seu agente precisa superar.</p>
                <button
                  className="btn"
                  disabled={disabled}
                  onClick={() => void run((v) => api.lab.testBaseline(v.version, split))}
                >
                  {busy && <Spinner />} Testar a linha de base
                </button>
              </section>
              <details className="lab-script">
                <summary>Testar um sistema que roda fora do painel</summary>
                <AnswersUpload
                  key={current.version}
                  version={current}
                  kind={kind}
                  split={split}
                  disabled={disabled}
                  onSend={(system, file) =>
                    run(async (v) => api.lab.testAnswers(v.version, split, system, await readText(file)))
                  }
                />
              </details>
            </div>
          </div>
        )}
      </div>

      {job && (running || job.status === "cancelled") && (
        <TestQueue
          job={job}
          onCancel={() => void api.lab.cancelJob(job.job_id).then(setJob, (e) => setError(message(e)))}
        />
      )}
      {job?.status === "cancelled" && <Notice>Teste interrompido: nada foi gravado.</Notice>}

      {current && kind && shown && !running && (
        <TestReport key={shown.test_id} report={shown} version={current} kind={kind} tests={tests} onSelect={setSelected} />
      )}
      {current && !shown && !running && (
        <p className="empty">Nenhum teste em {SPLITS[split].label.toLowerCase()} neste Golden Dataset.</p>
      )}
    </div>
  );
}

/** O que a linha de base faz em cada tipo (ver `baseline` em `scripts/golden_lab/genai_eval.py`). */
const BASELINES: Record<string, string> = {
  classification: "Copia a classe do exemplo mais parecido da memória.",
  multilabel: "Copia os rótulos do exemplo mais parecido da memória.",
  levels: "Copia o nível do exemplo mais parecido da memória.",
  comparison: "Conta as palavras que os dois textos têm em comum.",
  entities: "Procura entidades já vistas na memória e trechos com o mesmo formato.",
  summary: "Devolve as primeiras frases do texto.",
  generation: "Devolve o próprio material de apoio.",
  extraction: "Lê os trechos no formato “campo: valor”.",
  tools: "Chama a ferramenta cuja descrição mais se parece com o pedido.",
  search: "Procura por palavras na base de apoio.",
};

/** Escolhe um agente do mesmo tipo de caso e o roda contra o conjunto. */
function AgentRun(props: {
  version: LabVersion;
  kind: LabKind;
  cases: number;
  agentId?: string;
  running: boolean;
  disabled: boolean;
  onRun: (agentId: string, judgeModel: string | null) => void;
}) {
  const { kind, cases } = props;
  const { agents, config, goTo } = usePanel();
  const mine = agents.filter((a) => a.kind === kind.id);
  const [picked, setPicked] = useState(props.agentId ?? "");
  const [judging, setJudging] = useState(false);
  const [judge, setJudge] = useState(config.llm.model);
  const agent = mine.find((a) => a.id === picked) ?? mine[0];
  const memory = props.version.cases.filter((c) => c.split === "memory").length;

  function run() {
    if (!agent) return;
    const review = judging ? `, mais uma do juiz (${judge}) para cada resposta com a decisão certa` : "";
    const question =
      `Testar ${agent.name} em ${plural(cases, "caso", "casos")}? Uma chamada a ${agent.model} por caso${review}. ` +
      "Respostas iguais às anteriores vêm do cache, sem custo.";
    if (confirm(question)) props.onRun(agent.id, judging ? judge : null);
  }

  return (
    <section className="lab-method">
      <h3>Seu agente</h3>
      {!agent ? (
        <>
          <p>Ainda não há agente de {kind.name.toLowerCase()}. Crie um: ele já vem com instruções de partida para esta tarefa.</p>
          <button className="btn btn-primary" onClick={() => goTo("agents", { newAgentKind: kind.id })}>
            Criar um agente
          </button>
        </>
      ) : (
        <>
          <label className="field" style={{ width: "100%" }}>
            Agente
            <select className="input" value={agent.id} onChange={(e) => setPicked(e.target.value)}>
              {mine.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </select>
          </label>
          <p className="small">
            <span className="mono">{agent.model}</span> · {plural(agent.examples, "exemplo", "exemplos")} da memória por caso ({memory} no dataset). O agente
            recebe a entrada{kind.corpus_name && `, a lista de ${kind.corpus_name.toLowerCase()}`} e as classes, nunca a referência
            do caso testado.
          </p>
          {kind.scorer === "checklist" && (
            <>
              <label className="check">
                <input type="checkbox" checked={judging} onChange={(e) => setJudging(e.target.checked)} />
                <span>
                  Usar um LLM juiz para conferir o conteúdo
                  <br />
                  <span className="small muted">
                    Sem ele, cada fato é procurado no texto da resposta: frases equivalentes não previstas contam como falta.
                  </span>
                </span>
              </label>
              {judging && <ModelPicker value={judge} onChange={setJudge} />}
            </>
          )}
          <div className="row">
            <button
              className="btn btn-primary"
              disabled={props.disabled || cases === 0 || (judging && judge.endsWith(":"))}
              onClick={run}
            >
              {props.running && <Spinner />} {props.running ? "Teste em andamento…" : `Testar em ${plural(cases, "caso", "casos")}`}
            </button>
            <button className="btn" onClick={() => goTo("agents", { agentId: agent.id })}>
              Editar o agente
            </button>
          </div>
        </>
      )}
    </section>
  );
}

/** Baixa as entradas, a pessoa roda o próprio sistema e envia o CSV com as respostas. */
function AnswersUpload(props: {
  version: LabVersion;
  kind: LabKind;
  split: LabSplit;
  disabled: boolean;
  onSend: (system: string, file: File) => Promise<void>;
}) {
  const { version, kind, split } = props;
  const [system, setSystem] = useState("");
  const [file, setFile] = useState<File | null>(null);
  return (
    <form
      className="stack"
      style={{ justifyItems: "start" }}
      onSubmit={(e) => {
        e.preventDefault();
        if (system.trim() && file) void props.onSend(system.trim(), file);
      }}
    >
      <p className="small text-2">Baixe as entradas, rode o seu sistema em qualquer linguagem e envie o mesmo CSV com as respostas.</p>
      <a className="btn" href={api.lab.inputsUrl(version.version, split)} download>
        Baixar as entradas ({SPLITS[split].label.toLowerCase()})
      </a>
      <label className="field">
        Nome do sistema
        <input
          className="input"
          value={system}
          maxLength={200}
          placeholder="ex.: chatbot v2, prompt B"
          onChange={(e) => setSystem(e.target.value)}
        />
      </label>
      <label className="field">
        CSV com as respostas
        <input className="input" type="file" accept=".csv,text/csv" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
      </label>
      <button className="btn btn-primary" disabled={props.disabled || !system.trim() || !file}>
        Avaliar as respostas
      </button>
      <details>
        <summary>O que preencher em cada coluna</summary>
        <dl className="kv">
          <dt>label</dt>
          <dd>
            {classesOf(version.task)
              .map((c) => c.label)
              .join(", ")}
            {kind.answer_name && ". Informe quando o sistema recusar: em branco, uma resposta preenchida conta como atendida"}
          </dd>
          {kind.answer_name && (
            <>
              <dt>answer</dt>
              <dd>{kind.id === "entities" ? "TIPO=trecho, separados por |" : ANSWER_COLUMN[kind.scorer]}</dd>
            </>
          )}
          {kind.scorer === "checklist" && (
            <>
              <dt>sources</dt>
              <dd>IDs dos documentos citados, separados por |</dd>
              <dt>verdict</dt>
              <dd>opcional: sim ou não, dado por uma pessoa ou por um LLM juiz. Vale no lugar da conferência dos fatos</dd>
            </>
          )}
        </dl>
      </details>
    </form>
  );
}

const ANSWER_COLUMN: Record<LabKind["scorer"], string> = {
  exact: "",
  scale: "",
  set: "rótulos, separados por |",
  ranking: "IDs dos documentos, na ordem do ranking, separados por |",
  checklist: "o texto completo da resposta",
  fields: "campo=valor, separados por |",
  steps: "ferramentas chamadas, na ordem, separadas por >",
};
