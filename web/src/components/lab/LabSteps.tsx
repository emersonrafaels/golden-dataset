import { useState, type ReactNode } from "react";
import { num, pct } from "../../format";
import type { LabAudit, LabCase, LabDraft, LabKind, LabSuite, LabTask, LabVote } from "../../types";
import { DataTable, type Column } from "../DataTable";
import { Notice } from "../ui";
import {
  classesOf,
  groupsOf,
  newCase,
  nextIds,
  referenceOf,
  SPLIT_ORDER,
  SPLITS,
  SUITES,
  takesAnswer,
} from "./labMeta";

export interface StepProps {
  draft: LabDraft;
  audit: LabAudit | null;
  kind: LabKind;
  onChange: (draft: LabDraft) => void;
}

/** Troca um caso do rascunho pelo ID. */
const patchCase = (draft: LabDraft, id: string, patch: Partial<LabCase>): LabDraft => ({
  ...draft,
  cases: draft.cases.map((c) => (c.id === id ? { ...c, ...patch } : c)),
});

/** Classe com a cor dela e, se houver, a referência. */
export function VoteBadge({ vote, task }: { vote: { label: string; answer: string | null } | null; task: LabTask }) {
  if (!vote) return <span className="muted">sem voto</span>;
  const meta = classesOf(task).find((c) => c.id === vote.label);
  return (
    <div>
      <span className="badge">
        <span className="dot" style={{ background: meta?.color ?? "var(--critical)" }} aria-hidden />
        {meta?.label ?? (vote.label === "ERROR" ? "Erro técnico" : vote.label)}
      </span>
      {vote.answer && <div className="cell-sub lab-answer">{vote.answer}</div>}
    </div>
  );
}

/** Classe e referência de um julgamento. */
function VoteEditor(props: {
  label: string;
  value: LabVote | null;
  task: LabTask;
  kind: LabKind;
  /** referência sugerida, que entra ao escolher uma classe que a pede */
  proposal?: string;
  onChange: (vote: LabVote | null) => void;
}) {
  const { value, task, kind } = props;
  return (
    <div className="lab-vote">
      <select
        className="input"
        aria-label={`Classe: ${props.label}`}
        value={value?.label ?? ""}
        onChange={(e) => {
          const label = e.target.value;
          const proposal = label !== task.negative_label && takesAnswer(task, kind, label) ? props.proposal || null : null;
          props.onChange(label ? { label, answer: proposal } : null);
        }}
      >
        <option value="">Selecione…</option>
        {classesOf(task).map((c) => (
          <option key={c.id} value={c.id}>
            {c.label}
          </option>
        ))}
      </select>
      {value && takesAnswer(task, kind, value.label) && (
        <textarea
          className="input lab-text"
          rows={3}
          aria-label={`${kind.answer_name}: ${props.label}`}
          placeholder={kind.answer_name.toLowerCase()}
          value={value.answer ?? ""}
          onChange={(e) => props.onChange({ ...value, answer: e.target.value || null })}
        />
      )}
    </div>
  );
}

function Field(props: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="field" style={{ alignContent: "start" }}>
      {props.label}
      {props.children}
      {props.hint && <span className="small">{props.hint}</span>}
    </label>
  );
}

/** Texto do caso com ID e contexto; na comparação, o contexto é o segundo texto e tem o mesmo peso. */
function CaseText({ c, kind, children }: { c: LabCase; kind: LabKind; children?: ReactNode }) {
  return (
    <div>
      {kind.context_required && <div className="cell-sub">{kind.text_name}</div>}
      <div className="cell-strong lab-answer">{c.text || <span className="muted">sem texto</span>}</div>
      {kind.context_required && (
        <>
          <div className="cell-sub">{kind.context_name}</div>
          <div className="cell-strong lab-answer">{c.context || <span className="muted">sem texto</span>}</div>
        </>
      )}
      <div className="cell-sub lab-answer">
        <span className="mono">{c.id}</span>
        {!kind.context_required && c.context && ` · ${c.context}`}
      </div>
      {children}
    </div>
  );
}

// -- 1. Tarefa ---------------------------------------------------------------------------

const ROLES = [
  { id: "", label: "Entra na nota" },
  { id: "critical_label", label: "Não pode ser perdida" },
  { id: "negative_label", label: "Recusa" },
  { id: "abstain_label", label: "Fora da nota" },
] as const;

/** Classes da tarefa: nome, descrição e papel na avaliação. Nos níveis, a ordem é a própria escala. */
function LabelsEditor({ draft, kind, onChange }: Pick<StepProps, "draft" | "kind" | "onChange">) {
  const { task } = draft;
  const entries = Object.entries(task.labels);
  const scale = kind.scorer === "scale";
  const set = (patch: Partial<LabTask>) => onChange({ ...draft, task: { ...task, ...patch } });
  const roleOf = (name: string) => ROLES.find((r) => r.id && task[r.id] === name)?.id ?? "";

  function rename(from: string, raw: string) {
    const to = raw.trim();
    if (!to || to === from || to in task.labels) return;
    const swap = <T extends string | null>(name: T) => (name === from ? (to as T) : name);
    const vote = (v: LabVote | null) => v && { ...v, label: swap(v.label) };
    onChange({
      ...draft,
      task: {
        ...task,
        labels: Object.fromEntries(entries.map(([n, d]) => [swap(n), d])),
        negative_label: swap(task.negative_label),
        abstain_label: swap(task.abstain_label),
        critical_label: swap(task.critical_label),
      },
      // Os votos acompanham o novo nome.
      cases: draft.cases.map((c) => ({
        ...c,
        votes: [vote(c.votes[0]), vote(c.votes[1])],
        adjudication: vote(c.adjudication),
      })),
    });
  }

  function setRole(name: string, role: string) {
    const patch: Partial<LabTask> = {};
    for (const { id } of ROLES) if (id && task[id] === name) patch[id] = null;
    if (role) patch[role as "negative_label"] = name;
    set(patch);
  }

  function add() {
    let n = entries.length + 1;
    while (`CLASSE_${n}` in task.labels) n += 1;
    set({ labels: { ...task.labels, [`CLASSE_${n}`]: "" } });
  }

  function move(at: number, to: number) {
    const next = [...entries];
    next.splice(to, 0, ...next.splice(at, 1));
    set({ labels: Object.fromEntries(next) });
  }

  function remove(name: string) {
    const used = draft.cases.filter((c) => c.votes.some((v) => v?.label === name) || c.adjudication?.label === name).length;
    if (used && !confirm(`${used} casos usam a classe ${name}. Remover mesmo assim? Eles precisarão de outro voto.`)) return;
    const patch: Partial<LabTask> = { labels: Object.fromEntries(entries.filter(([n]) => n !== name)) };
    for (const { id } of ROLES) if (id && task[id] === name) patch[id] = null;
    set(patch);
  }

  return (
    <fieldset className="lab-labels">
      <legend>{scale ? "Níveis, do mais baixo ao mais alto" : "Classes"}</legend>
      <ul className={scale ? "ordered" : undefined}>
        {entries.map(([name, description], at) => (
          <li key={name}>
            {scale && (
              <span className="row nowrap" style={{ gap: 4, flexWrap: "nowrap" }}>
                <button className="btn btn-sm icon-btn" disabled={at === 0} onClick={() => move(at, at - 1)} aria-label={`Subir ${name}`}>
                  ↑
                </button>
                <button
                  className="btn btn-sm icon-btn"
                  disabled={at === entries.length - 1}
                  onClick={() => move(at, at + 1)}
                  aria-label={`Descer ${name}`}
                >
                  ↓
                </button>
              </span>
            )}
            <input
              className="input mono"
              aria-label={`Nome da classe ${name}`}
              defaultValue={name}
              onBlur={(e) => {
                rename(name, e.target.value);
                e.target.value = name; // se o nome não serviu, volta; se serviu, a linha é refeita
              }}
            />
            <input
              className="input"
              aria-label={`Descrição da classe ${name}`}
              placeholder="quando usar"
              value={description}
              onChange={(e) => set({ labels: { ...task.labels, [name]: e.target.value } })}
            />
            <select
              className="input"
              aria-label={`Papel da classe ${name}`}
              value={roleOf(name)}
              onChange={(e) => setRole(name, e.target.value)}
            >
              {ROLES.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.label}
                </option>
              ))}
            </select>
            <button className="btn btn-sm btn-ghost" onClick={() => remove(name)} aria-label={`Remover a classe ${name}`}>
              Remover
            </button>
          </li>
        ))}
      </ul>
      <button className="btn btn-sm" onClick={add}>
        {scale ? "Incluir nível" : "Incluir classe"}
      </button>
      {kind.scorer === "set" && (
        <p className="small muted" style={{ marginTop: 8 }}>
          Estas classes só dizem se há resposta. A lista de {kind.corpus_name.toLowerCase()} fica no passo 2.
        </p>
      )}
    </fieldset>
  );
}

export function TaskStep(props: StepProps & { kinds: LabKind[]; onKind: (kind: LabKind) => void }) {
  const { draft, kind, onChange } = props;
  const { task } = draft;
  const set = (patch: Partial<LabTask>) => onChange({ ...draft, task: { ...task, ...patch } });
  return (
    <div className="stack" style={{ gap: 18 }}>
      <fieldset className="lab-kinds" data-tour="lab-kinds">
        <legend>Tipo de caso</legend>
        {props.kinds.map((k) => (
          <label key={k.id}>
            <input type="radio" name="lab-kind" value={k.id} checked={k.id === kind.id} onChange={() => props.onKind(k)} />
            <span>
              <b>{k.name}</b>
              <small>{k.summary}</small>
            </span>
          </label>
        ))}
      </fieldset>
      <dl className="kv lab-rules">
        <dt>O que é acertar</dt>
        <dd>{kind.pass_rule}</dd>
        <dt>Erro impeditivo</dt>
        <dd>{kind.critical_rule}</dd>
      </dl>
      <Field label="Pergunta avaliável" hint="Precisa ter resposta sim ou não. “Meu LLM é bom?” é ampla demais.">
        <textarea className="input lab-text" rows={2} placeholder={kind.question} value={task.question} onChange={(e) => set({ question: e.target.value })} />
      </Field>
      <Field label="Unidade de análise" hint="O que é um caso.">
        <textarea className="input lab-text" rows={2} placeholder={kind.unit_of_analysis} value={task.unit_of_analysis} onChange={(e) => set({ unit_of_analysis: e.target.value })} />
      </Field>
      <Field label="Erro que não pode passar">
        <textarea className="input lab-text" rows={2} placeholder={kind.critical_error} value={task.critical_error} onChange={(e) => set({ critical_error: e.target.value })} />
      </Field>
      <LabelsEditor draft={draft} kind={kind} onChange={onChange} />
      <div className="lab-criteria">
        <Field label="Acerto mínimo no núcleo (%)" hint="Comparado com o limite inferior do intervalo.">
          <input
            className="input"
            type="number"
            min={1}
            max={99}
            value={Math.round(task.min_accuracy * 100)}
            onChange={(e) => set({ min_accuracy: Math.min(99, Math.max(1, Number(e.target.value) || 1)) / 100 })}
          />
        </Field>
        <Field label="Erros impeditivos tolerados" hint="Contados nos dois recortes.">
          <input
            className="input"
            type="number"
            min={0}
            value={task.max_critical_errors}
            onChange={(e) => set({ max_critical_errors: Math.max(0, Math.floor(Number(e.target.value) || 0)) })}
          />
        </Field>
        {kind.scorer === "ranking" && (
          <Field label="Resultados avaliados (top k)" hint="O que o usuário vê, ou o que vai para o prompt.">
            <input
              className="input"
              type="number"
              min={1}
              max={100}
              value={task.top_k}
              onChange={(e) => set({ top_k: Math.min(100, Math.max(1, Math.floor(Number(e.target.value) || 1))) })}
            />
          </Field>
        )}
        <Field label="Responsável pela versão">
          <input className="input" value={task.owner} onChange={(e) => set({ owner: e.target.value })} />
        </Field>
      </div>
    </div>
  );
}

// -- 2. Amostra --------------------------------------------------------------------------

/** Cola uma lista: um registro por linha, com as colunas separadas por ";" ou tabulação. */
function PasteList(props: { title: string; hint: string; columns: number; onAdd: (rows: string[][]) => void }) {
  const [text, setText] = useState("");
  const rows = text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => {
      const [first, ...rest] = line.split(/[;\t]/);
      // Na última coluna, o ";" é texto.
      const kept = [first, ...rest.slice(0, props.columns - 2), rest.slice(props.columns - 2).join(";")];
      return kept.map((cell) => (cell ?? "").trim());
    });
  return (
    <details>
      <summary>{props.title}</summary>
      <div className="stack" style={{ gap: 10, marginTop: 8 }}>
        <Field label="Um por linha" hint={props.hint}>
          <textarea className="input lab-text" rows={5} value={text} onChange={(e) => setText(e.target.value)} />
        </Field>
        <button
          className="btn"
          style={{ justifySelf: "start" }}
          disabled={rows.length === 0}
          onClick={() => {
            props.onAdd(rows);
            setText("");
          }}
        >
          Incluir {rows.length || ""} {rows.length === 1 ? "linha" : "linhas"}
        </button>
      </div>
    </details>
  );
}

/** Textos da base de apoio, que muda de papel conforme o tipo de caso. */
function corpusTexts(kind: LabKind) {
  if (kind.scorer === "steps")
    return {
      hint: "As ferramentas que o agente pode chamar. A referência só aceita nomes desta lista.",
      id: "Nome da ferramenta",
      example: "buscar_pedido",
      text: "O que ela faz",
    };
  if (kind.scorer === "set")
    return kind.id === "entities"
      ? {
          hint: "Os tipos que o agente deve procurar. A referência só aceita tipos desta lista.",
          id: "Tipo de entidade",
          example: "PESSOA",
          text: "O que conta como este tipo",
        }
      : {
          hint: "Os rótulos que o agente pode usar, com a descrição que ele vai ler. A referência só aceita rótulos desta lista.",
          id: "Rótulo",
          example: "ENTREGA",
          text: "Quando usar",
        };
  return {
    hint: "A base que o agente consulta. A referência só aceita IDs desta lista, e a linha de base procura nela. Para uma base grande, inclua os documentos citados e alguns parecidos.",
    id: "ID do documento",
    example: "DOC-01",
    text: "Texto",
  };
}

/** Base de apoio: documentos, ferramentas, rótulos ou tipos de entidade. */
function CorpusEditor({ draft, kind, onChange }: StepProps) {
  const [id, setId] = useState("");
  const [text, setText] = useState("");
  const { corpus } = draft;
  const taken = new Set(corpus.map((d) => d.id));
  const texts = corpusTexts(kind);
  const add = (documents: { id: string; text: string }[]) => {
    const known = new Set(taken);
    const fresh = documents.filter((d) => d.id && !known.has(d.id) && known.add(d.id));
    if (fresh.length) onChange({ ...draft, corpus: [...corpus, ...fresh] });
  };
  return (
    <section className="stack" style={{ gap: 12 }}>
      <h3>
        {kind.corpus_name} <span className="muted">({corpus.length})</span>
      </h3>
      <p className="small muted">
        {texts.hint}
      </p>
      {corpus.length > 0 && (
        <details>
          <summary>Ver e editar</summary>
          <ul className="lab-corpus">
            {corpus.map((d) => (
              <li key={d.id}>
                <span className="mono">{d.id}</span>
                <textarea
                  className="input lab-text"
                  rows={2}
                  aria-label={`Texto de ${d.id}`}
                  value={d.text}
                  onChange={(e) =>
                    onChange({ ...draft, corpus: corpus.map((x) => (x.id === d.id ? { ...x, text: e.target.value } : x)) })
                  }
                />
                <button
                  className="btn btn-sm btn-ghost"
                  aria-label={`Tirar ${d.id}`}
                  onClick={() => onChange({ ...draft, corpus: corpus.filter((x) => x.id !== d.id) })}
                >
                  Tirar
                </button>
              </li>
            ))}
          </ul>
        </details>
      )}
      <form
        className="lab-corpus-add"
        onSubmit={(e) => {
          e.preventDefault();
          if (!id.trim() || taken.has(id.trim())) return;
          add([{ id: id.trim(), text: text.trim() }]);
          setId("");
          setText("");
        }}
      >
        <Field label={texts.id} hint={taken.has(id.trim()) ? "Já existe." : undefined}>
          <input className="input mono" value={id} placeholder={texts.example} onChange={(e) => setId(e.target.value)} />
        </Field>
        <Field label={texts.text}>
          <input className="input" value={text} onChange={(e) => setText(e.target.value)} />
        </Field>
        <button className="btn" disabled={!id.trim() || taken.has(id.trim())}>
          Incluir
        </button>
      </form>
      <PasteList
        title="Colar uma lista"
        hint={`${texts.id.toLowerCase()} ; ${texts.text.toLowerCase()}`}
        columns={2}
        onAdd={(rows) => add(rows.map(([a, b]) => ({ id: a, text: b })))}
      />
    </section>
  );
}

export function SampleStep(props: StepProps) {
  const { draft, kind, onChange } = props;
  const [text, setText] = useState("");
  const [context, setContext] = useState("");
  const [proposal, setProposal] = useState("");
  const [suite, setSuite] = useState<LabSuite>("challenge");
  const taken = new Set(draft.cases.map((c) => c.id));
  const complete = Boolean(text.trim() && (context.trim() || !kind.context_required));
  const contextHint = kind.context_required ? "" : " (opcional)";
  const add = (cases: LabCase[]) => onChange({ ...draft, cases: [...draft.cases, ...cases] });

  function addOwn() {
    const [id] = nextIds(taken, 1);
    add([newCase({ id, text: text.trim(), context: context.trim() || null, proposal: proposal.trim() }, suite)]);
    setText("");
    setProposal("");
    if (kind.context_required) setContext("");
  }

  const suiteSelect = (value: LabSuite, change: (s: LabSuite) => void, label: string) => (
    <select className="input" aria-label={label} value={value} onChange={(e) => change(e.target.value as LabSuite)}>
      {(Object.keys(SUITES) as LabSuite[]).map((s) => (
        <option key={s} value={s}>
          {SUITES[s].label}
        </option>
      ))}
    </select>
  );

  const columns: Column<LabCase>[] = [
    { key: "id", label: "ID", value: (c) => c.id, className: "mono nowrap", render: (c) => c.id },
    {
      key: "text",
      label: kind.text_name,
      value: (c) => c.text,
      render: (c) => (
        <>
          <span className="cell-strong lab-answer">{c.text || <span className="muted">sem texto</span>}</span>
          {c.context && (
            <div className={kind.context_required ? "lab-answer" : "cell-sub lab-answer"}>{c.context}</div>
          )}
        </>
      ),
    },
    {
      key: "suite",
      label: "Recorte",
      value: (c) => SUITES[c.suite].label,
      filter: "select",
      render: (c) => suiteSelect(c.suite, (s) => onChange(patchCase(draft, c.id, { suite: s })), `Recorte de ${c.id}`),
    },
    {
      key: "remove",
      label: "",
      render: (c) => (
        <button
          className="btn btn-sm btn-ghost"
          onClick={() => onChange({ ...draft, cases: draft.cases.filter((x) => x.id !== c.id) })}
          aria-label={`Tirar ${c.id} da amostra`}
        >
          Tirar
        </button>
      ),
    },
  ];

  return (
    <div className="stack" style={{ gap: 22 }}>
      {kind.corpus_name && <CorpusEditor {...props} />}
      <section className="stack" style={{ gap: 16 }}>
        <h3>Casos</h3>
        <div className="grid grid-2">
          {(Object.keys(SUITES) as LabSuite[]).map((s) => (
            <div className="kpi" key={s}>
              <div className="kpi-label">{SUITES[s].label}</div>
              <div className="kpi-value">{draft.cases.filter((c) => c.suite === s).length}</div>
              <div className="kpi-sub">{SUITES[s].hint}</div>
            </div>
          ))}
        </div>
        <form
          className="lab-new"
          onSubmit={(e) => {
            e.preventDefault();
            if (complete) addOwn();
          }}
        >
          <Field label={kind.text_name}>
            <textarea
              className="input lab-text"
              rows={2}
              value={text}
              placeholder="como aparece na operação, com abreviações e erros"
              onChange={(e) => setText(e.target.value)}
            />
          </Field>
          <Field label={`${kind.context_name}${contextHint}`}>
            <textarea className="input lab-text" rows={2} value={context} onChange={(e) => setContext(e.target.value)} />
          </Field>
          {kind.answer_name && (
            <Field
              label={`${kind.answer_name}: proposta (opcional)`}
              hint="Quem cria o caso sugere; os dois revisores recebem o mesmo texto e corrigem. Nunca copie a saída do sistema avaliado."
            >
              <textarea className="input lab-text" rows={2} value={proposal} onChange={(e) => setProposal(e.target.value)} />
            </Field>
          )}
          <div className="row" style={{ alignItems: "flex-end" }}>
            <Field label="Recorte">{suiteSelect(suite, setSuite, "Recorte do novo caso")}</Field>
            <button className="btn btn-primary" disabled={!complete}>
              Incluir caso
            </button>
          </div>
        </form>
        <PasteList
          title="Colar vários casos no núcleo"
          hint={`${kind.text_name.toLowerCase()} ; ${kind.context_name.toLowerCase()}${contextHint}`}
          columns={2}
          onAdd={(rows) => {
            const ids = nextIds(taken, rows.length);
            add(rows.map(([a, b], i) => newCase({ id: ids[i], text: a, context: b || null }, "core")));
          }}
        />
        {draft.cases.length > 0 && (
          <DataTable label="Amostra" rows={draft.cases} columns={columns} rowKey={(c) => c.id} empty="Nenhum caso com esse filtro." />
        )}
      </section>
    </div>
  );
}

// -- 3. Rubrica --------------------------------------------------------------------------

export function RubricStep({ draft, kind, onChange }: StepProps) {
  const set = (rubric: string) => onChange({ ...draft, task: { ...draft.task, rubric } });
  return (
    <div className="lab-two">
      <div className="stack">
        <Field label="Rubrica" hint="Os revisores leem este texto no passo 4.">
          <textarea className="input lab-text" rows={12} value={draft.task.rubric} onChange={(e) => set(e.target.value)} />
        </Field>
        {!draft.task.rubric.trim() && (
          <button className="btn" style={{ justifySelf: "start" }} onClick={() => set(kind.rubric)}>
            Partir do modelo de {kind.name}
          </button>
        )}
      </div>
      <dl className="lab-outcomes">
        {classesOf(draft.task).map((c) => (
          <div key={c.id}>
            <dt className="badge">
              <span className="dot" style={{ background: c.color }} aria-hidden />
              {c.label}
            </dt>
            <dd>{c.hint}</dd>
          </div>
        ))}
        {kind.answer_name && (
          <div>
            <dt>
              <b>{kind.answer_name}</b>
            </dt>
            <dd>{kind.answer_hint}</dd>
          </div>
        )}
      </dl>
    </div>
  );
}

// -- 4. Rotulagem independente -------------------------------------------------------------

export function LabelStep({ draft, kind, onChange }: StepProps) {
  const [reviewer, setReviewer] = useState<0 | 1>(0);
  const [onlyMissing, setOnlyMissing] = useState(false);
  const voted = (r: 0 | 1) => draft.cases.filter((c) => c.votes[r]).length;
  const synthetic = draft.cases.filter((c) => c.synthetic).length;
  const shown = draft.cases.filter((c) => !onlyMissing || !c.votes[reviewer]);

  // Voto novo invalida a decisão e a auditoria que vieram depois dele.
  const vote = (c: LabCase, value: LabVote | null) => {
    const votes: LabCase["votes"] = [...c.votes];
    votes[reviewer] = value;
    onChange(patchCase(draft, c.id, { votes, adjudication: null, adjudication_reason: "", audit: null }));
  };

  function clearExample() {
    if (!confirm(`Apagar os votos, decisões e pareceres de ${synthetic} casos do exemplo para você rotular?`)) return;
    onChange({
      ...draft,
      cases: draft.cases.map((c) =>
        c.synthetic
          ? { ...c, votes: [null, null], adjudication: null, adjudication_reason: "", audit: null, synthetic: false }
          : c,
      ),
    });
  }

  return (
    <div className="stack" style={{ gap: 16 }}>
      {synthetic > 0 && (
        <Notice>
          <span>
            Os votos de {synthetic} casos vieram do exemplo didático e não são de especialistas. A ficha da versão registra
            isso.{" "}
            <button className="btn btn-sm" onClick={clearExample}>
              Apagar e rotular eu mesmo
            </button>
          </span>
        </Notice>
      )}
      <div className="row">
        <div className="chips" role="group" aria-label="Quem está votando">
          {([0, 1] as const).map((r) => (
            <button key={r} className="chip" aria-pressed={reviewer === r} onClick={() => setReviewer(r)}>
              Revisor {r === 0 ? "A" : "B"}{" "}
              <span className="count">
                {voted(r)}/{draft.cases.length}
              </span>
            </button>
          ))}
        </div>
        <label className="check">
          <input type="checkbox" checked={onlyMissing} onChange={(e) => setOnlyMissing(e.target.checked)} />
          Só os que faltam
        </label>
        <span className="spacer" />
        <span className="small muted">O voto do outro revisor fica oculto.</span>
      </div>
      {draft.task.rubric.trim() && (
        <details>
          <summary>Rubrica em vigor</summary>
          <p className="lab-rubric">{draft.task.rubric}</p>
        </details>
      )}
      {kind.answer_name && (
        <p className="small muted">
          <b>{kind.answer_name}:</b> {kind.answer_hint}
        </p>
      )}
      <ul className="lab-cases">
        {shown.map((c) => (
          <li key={`${reviewer}-${c.id}`}>
            <CaseText c={c} kind={kind} />
            <VoteEditor
              label={`${c.id}, revisor ${reviewer === 0 ? "A" : "B"}`}
              value={c.votes[reviewer]}
              task={draft.task}
              kind={kind}
              proposal={c.proposal}
              onChange={(v) => vote(c, v)}
            />
            <textarea
              className="input lab-text"
              rows={2}
              aria-label={`Evidência de ${c.id}`}
              placeholder="evidência: o fato ou trecho que sustenta o voto"
              value={c.evidence}
              onChange={(e) => onChange(patchCase(draft, c.id, { evidence: e.target.value }))}
            />
          </li>
        ))}
      </ul>
      {shown.length === 0 && <p className="empty">{draft.cases.length ? "Nada faltando para este revisor." : "Inclua casos no passo 2."}</p>}
    </div>
  );
}

// -- 5. Adjudicação e auditoria ------------------------------------------------------------

export function AdjudicateStep({ draft, audit, kind, onChange }: StepProps) {
  const agreement = audit?.agreement;
  const sample = new Set(audit?.audit_sample ?? []);
  const conflicts = new Set(audit?.conflicts ?? []);
  const toDecide = draft.cases.filter((c) => conflicts.has(c.id) || c.adjudication || c.audit === false);
  const decide = (c: LabCase, adjudication: LabVote | null) =>
    onChange(patchCase(draft, c.id, { adjudication, audit: null }));

  return (
    <div className="stack" style={{ gap: 22 }}>
      <section className="stack">
        <h3>Concordância antes da adjudicação</h3>
        <div className="kpis">
          <div className="kpi">
            <div className="kpi-label">Kappa de Cohen</div>
            <div className="kpi-value">{num(agreement?.kappa)}</div>
            <div className="kpi-sub">mínimo de 0,80 em {agreement?.n ?? 0} casos com dois votos</div>
          </div>
          <div className="kpi">
            <div className="kpi-label">Acordo observado</div>
            <div className="kpi-value">{pct(agreement?.observed, 0)}</div>
            <div className="kpi-sub">mesma classe nos dois votos</div>
          </div>
          <div className="kpi">
            <div className="kpi-label">Acordo esperado</div>
            <div className="kpi-value">{pct(agreement?.expected, 0)}</div>
            <div className="kpi-sub">só pela frequência de cada classe</div>
          </div>
          {agreement?.items != null && (
            <div className="kpi">
              <div className="kpi-label">Itens em comum</div>
              <div className="kpi-value">{pct(agreement.items, 0)}</div>
              <div className="kpi-sub">F1 da referência, quando a classe é a mesma; só informa</div>
            </div>
          )}
        </div>
        <p className="small muted">
          Kappa mede consistência entre pessoas, não acerto: dois revisores podem concordar e estar errados. Por isso existe a
          auditoria abaixo.
        </p>
      </section>

      <section className="stack">
        <h3>Conflitos</h3>
        {toDecide.length === 0 && <p className="small muted">Nenhum caso para decidir.</p>}
        {toDecide.map((c) => (
          <article className="lab-conflict" key={c.id}>
            <CaseText c={c} kind={kind}>
              <div className="small text-2">{c.evidence || "sem evidência registrada"}</div>
              {c.audit === false && <div className="small lab-bad">✕ Reprovado na auditoria: corrija a referência.</div>}
            </CaseText>
            <div className="lab-sides">
              {([0, 1] as const).map((r) => (
                <div key={r}>
                  <div className="step-index">Revisor {r === 0 ? "A" : "B"}</div>
                  <VoteBadge vote={c.votes[r]} task={draft.task} />
                  <button
                    className="btn btn-sm"
                    disabled={!c.votes[r]}
                    aria-label={`Ficar com o voto do revisor ${r === 0 ? "A" : "B"} em ${c.id}`}
                    onClick={() => decide(c, c.votes[r])}
                  >
                    Ficar com este
                  </button>
                </div>
              ))}
            </div>
            <div className="lab-decision">
              <VoteEditor
                label={`${c.id}, decisão final`}
                value={c.adjudication}
                task={draft.task}
                kind={kind}
                onChange={(v) => decide(c, v)}
              />
              <input
                className="input"
                aria-label={`Motivo da decisão em ${c.id}`}
                placeholder="motivo da decisão, com a regra aplicada"
                value={c.adjudication_reason}
                onChange={(e) => onChange(patchCase(draft, c.id, { adjudication_reason: e.target.value }))}
              />
            </div>
          </article>
        ))}
      </section>

      <section className="stack">
        <h3>Auditoria independente</h3>
        <p className="small muted">
          {sample.size} casos sorteados (20% da base, no mínimo 3). Quem audita não deve ter rotulado e confere a evidência, não a
          opinião.
        </p>
        <ul className="lab-cases lab-audit">
          {draft.cases
            .filter((c) => sample.has(c.id))
            .map((c) => {
              const reference = referenceOf(c, conflicts.has(c.id));
              return (
                <li key={c.id}>
                  <CaseText c={c} kind={kind}>
                    <div className="small text-2">{c.evidence || "sem evidência registrada"}</div>
                  </CaseText>
                  <div>{reference ? <VoteBadge vote={reference} task={draft.task} /> : <span className="muted small">sem referência ainda</span>}</div>
                  <div className="chips" role="group" aria-label={`Parecer do auditor em ${c.id}`}>
                    <button className="chip" disabled={!reference} aria-pressed={c.audit === true} onClick={() => onChange(patchCase(draft, c.id, { audit: true }))}>
                      ✓ Correta
                    </button>
                    <button className="chip" disabled={!reference} aria-pressed={c.audit === false} onClick={() => onChange(patchCase(draft, c.id, { audit: false }))}>
                      ✕ Incorreta
                    </button>
                  </div>
                </li>
              );
            })}
        </ul>
      </section>
    </div>
  );
}

// -- 6. Separação e gate -------------------------------------------------------------------

export function SplitStep({ draft, audit, onChange }: StepProps) {
  const groups = groupsOf(draft.cases);
  const ungrouped = draft.cases.filter((c) => !c.group_id);
  // Abre sozinho só na entrada: fechar ao preencher o último caso interromperia a digitação.
  const [editing, setEditing] = useState(ungrouped.length > 0);

  // Ao entrar num grupo, o caso acompanha o destino dele.
  const regroup = (c: LabCase, group_id: string) => {
    const target = groups.find((g) => g.id === group_id && g.members.some((m) => m.id !== c.id));
    onChange(patchCase(draft, c.id, target?.split ? { group_id, split: target.split } : { group_id }));
  };

  return (
    <div className="stack" style={{ gap: 22 }}>
      <section className="stack">
        <h3>Destino de cada grupo</h3>
        <div className="kpis">
          {SPLIT_ORDER.map((s) => (
            <div className="kpi" key={s}>
              <div className="kpi-label">{SPLITS[s].label}</div>
              <div className="kpi-value">{draft.cases.filter((c) => c.split === s).length}</div>
              <div className="kpi-sub">{SPLITS[s].hint}</div>
            </div>
          ))}
        </div>
        {groups.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Grupo</th>
                  <th>Casos</th>
                  <th>Conjunto</th>
                </tr>
              </thead>
              <tbody>
                {groups.map((g) => (
                  <tr key={g.id}>
                    <td className="cell-strong">
                      {g.id}
                      {g.mixed && <div className="small lab-bad">⚠ dividido entre conjuntos</div>}
                    </td>
                    <td>
                      {g.members.map((m) => (
                        <div key={m.id}>
                          <span className="lab-clip">{m.text}</span>
                          {g.mixed && <span className="cell-sub"> · {m.split ? SPLITS[m.split].label : "sem conjunto"}</span>}
                        </div>
                      ))}
                    </td>
                    <td>
                      <select
                        className="input"
                        style={{ minWidth: 160 }}
                        aria-label={`Conjunto do grupo ${g.id}`}
                        value={g.split ?? ""}
                        onChange={(e) => {
                          const split = e.target.value as LabCase["split"];
                          onChange({ ...draft, cases: draft.cases.map((c) => (c.group_id === g.id ? { ...c, split } : c)) });
                        }}
                      >
                        <option value="" disabled>
                          Mover o grupo para…
                        </option>
                        {SPLIT_ORDER.map((s) => (
                          <option key={s} value={s}>
                            {SPLITS[s].label}
                          </option>
                        ))}
                      </select>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <details open={editing} onToggle={(e) => setEditing(e.currentTarget.open)}>
          <summary>
            Definir o grupo de cada caso{ungrouped.length > 0 && ` (${ungrouped.length} sem grupo)`}
          </summary>
          <datalist id="lab-groups">
            {groups.map((g) => (
              <option key={g.id} value={g.id} />
            ))}
          </datalist>
          <p className="small muted" style={{ marginBottom: 8 }}>
            Junte o que tem a mesma origem: revisões do mesmo documento, a mesma conversa e perguntas sobre o mesmo assunto.
          </p>
          <div className="lab-groups">
            {draft.cases.map((c) => (
              <label key={c.id} className="field">
                <span>
                  <span className="mono">{c.id}</span> <span className="lab-clip">{c.text}</span>
                </span>
                <input className="input" list="lab-groups" value={c.group_id} placeholder="ex.: Racks" onChange={(e) => regroup(c, e.target.value)} />
              </label>
            ))}
          </div>
        </details>
      </section>

      <section className="stack">
        <h3>Gate do dataset</h3>
        <div className="lab-gate">
          {audit?.controls.map((c) => (
            <div key={c.id} className={c.ok ? "ok" : "bad"}>
              <div className="lab-gate-head">
                <b>{c.name}</b>
                <span>{c.ok ? "✓ Atende" : "✕ Falha"}</span>
              </div>
              <p>{c.observed}</p>
              <p className="small muted">{c.rule}</p>
            </div>
          ))}
        </div>
        <p className="small muted">
          Passar no gate mostra que o conjunto está saudável, não que o modelo é bom. Grupos sem interseção também não garantem
          ausência de vazamento semântico: revise textos parecidos.
        </p>
      </section>
    </div>
  );
}
