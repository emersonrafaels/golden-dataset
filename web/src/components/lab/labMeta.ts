import type { LabCase, LabDraft, LabKind, LabSplit, LabSuite, LabTask, LabVote } from "../../types";

/** Passo do lab: as sete decisões do material oficial, com a tela que explica cada uma. */
export interface LabStepMeta {
  n: number;
  title: string;
  /** o que decidir neste passo */
  lead: string;
  /** telas do material oficial (`/golden-lab#<slug>`) */
  material: { slug: string; label: string }[];
}

export const LAB_STEPS: LabStepMeta[] = [
  {
    n: 1,
    title: "Defina a tarefa",
    lead: "Escolha o tipo de caso: ele define as classes de partida e como a resposta é conferida. Depois, uma pergunta de negócio, uma unidade de análise e o erro que não pode passar. Os critérios de aprovação são fixados agora, antes de qualquer resultado.",
    material: [
      { slug: "conceito", label: "O Golden é a sua régua" },
      { slug: "decisoes", label: "Sete decisões" },
    ],
  },
  {
    n: 2,
    title: "Desenhe a amostra",
    lead: "Separe o que representa a operação do que testa as fronteiras. Os dois recortes entram na base, mas os resultados nunca são somados.",
    material: [
      { slug: "amostra", label: "Mil casos, dois recortes" },
      { slug: "riscos", label: "Seis enganos" },
    ],
  },
  {
    n: 3,
    title: "Escreva a rubrica",
    lead: "Dois especialistas precisam chegar à mesma resposta lendo a mesma regra. Inclua o que é erro grave e quando não decidir.",
    material: [{ slug: "rubricas", label: "Quatro respostas possíveis" }],
  },
  {
    n: 4,
    title: "Rotule de forma independente",
    lead: "Dois revisores julgam cada caso sem ver o voto do outro nem a resposta do agente. A evidência é um fato do texto, não uma opinião.",
    material: [
      { slug: "curadoria", label: "Transforme pareceres em referência" },
      { slug: "contrato", label: "O que guardar" },
    ],
  },
  {
    n: 5,
    title: "Adjudique e valide",
    lead: "Divergência é um sinal para investigar. Resolva os conflitos com um motivo registrado e confira uma amostra sorteada.",
    material: [
      { slug: "kappa", label: "Kappa" },
      { slug: "politica", label: "Política de inclusão" },
    ],
  },
  {
    n: 6,
    title: "Separe e congele",
    lead: "Casos parecidos andam juntos: o grupo inteiro vai para um só conjunto. Com os seis controles atendidos, a base vira uma versão que não muda mais.",
    material: [
      { slug: "bases", label: "Cinco bases, cinco papéis" },
      { slug: "gate-dados", label: "Gate do dataset" },
    ],
  },
  {
    n: 7,
    title: "Teste um agente",
    lead: "Rode um agente nos casos reservados, veja as métricas e aplique os critérios do passo 1: aprovar, bloquear ou coletar mais casos.",
    material: [
      { slug: "incerteza", label: "Amostra e incerteza" },
      { slug: "gate", label: "Gate de mudança" },
    ],
  },
];

/** Uma classe da tarefa, pronta para a tela. */
export interface LabClass {
  id: string;
  label: string;
  color: string;
  hint: string;
}

const POSITIVE_COLORS = ["var(--series-1)", "var(--series-2)", "var(--series-3)"];
const SHARED_COLOR = "var(--muted)"; // da quarta classe em diante a cor se repete: o nome identifica

/** Classes da tarefa, na ordem em que foram definidas. */
export function classesOf(task: LabTask): LabClass[] {
  let positive = 0;
  return Object.entries(task.labels).map(([id, hint]) => ({
    id,
    label: id,
    hint,
    color:
      id === task.negative_label
        ? "var(--neutral)"
        : id === task.abstain_label
          ? "var(--warning)"
          : (POSITIVE_COLORS[positive++] ?? SHARED_COLOR),
  }));
}

/** A classe pede uma referência além do próprio nome? (espelha `Spec.takes_answer`) */
export function takesAnswer(task: LabTask, kind: LabKind, label: string): boolean {
  if (kind.scorer === "exact" || kind.scorer === "scale" || label === task.abstain_label) return false;
  return label !== task.negative_label || kind.scorer === "checklist" || kind.scorer === "steps";
}

/** Tarefa com as classes e os papéis iniciais do tipo; os textos escritos ficam. */
export const withKind = (task: LabTask, kind: LabKind): LabTask => ({
  ...task,
  kind: kind.id,
  labels: { ...kind.labels },
  negative_label: kind.negative_label,
  abstain_label: kind.abstain_label,
  critical_label: kind.critical_label,
});

export const SUITES: Record<LabSuite, { label: string; hint: string }> = {
  core: { label: "Núcleo representativo", hint: "estima a operação" },
  challenge: { label: "Suíte de desafio", hint: "testa as fronteiras" },
};

export const SPLITS: Record<LabSplit, { label: string; hint: string }> = {
  dev: { label: "Desenvolvimento", hint: "ajusta instruções, modelo e exemplos" },
  memory: { label: "Memória", hint: "exemplos que o agente pode consultar" },
  holdout: { label: "Holdout", hint: "reservado para decidir a mudança" },
};
export const SPLIT_ORDER = Object.keys(SPLITS) as LabSplit[];

/** Rascunho vazio, com as classes iniciais do tipo. */
export const emptyDraft = (kind: LabKind): LabDraft => ({
  task: withKind(
    {
      kind: kind.id,
      question: "",
      unit_of_analysis: "",
      critical_error: "",
      rubric: "",
      owner: "",
      min_accuracy: 0.8,
      max_critical_errors: 0,
      labels: {},
      negative_label: null,
      abstain_label: null,
      critical_label: null,
      top_k: 5,
    },
    kind,
  ),
  cases: [],
  corpus: [],
});

/** Caso novo, ainda sem votos, grupo nem destino. */
export const newCase = (
  input: { id: string; text: string; context: string | null; proposal?: string },
  suite: LabSuite,
): LabCase => ({
  proposal: "",
  ...input,
  suite,
  group_id: "",
  split: null,
  evidence: "",
  votes: [null, null],
  adjudication: null,
  adjudication_reason: "",
  audit: null,
  synthetic: false,
});

/** Referência final: adjudicação ou consenso; null enquanto não houver. */
export const referenceOf = (c: LabCase, conflict: boolean): LabVote | null =>
  c.adjudication ?? (c.votes[0] && c.votes[1] && !conflict ? c.votes[0] : null);

export const isEmptyDraft = (d: LabDraft) =>
  d.cases.length === 0 && d.corpus.length === 0 && !d.task.question && !d.task.rubric && !d.task.critical_error && !d.task.owner;

/** Tipos que mudaram de nome desde que o rascunho foi salvo. */
const RENAMED_KINDS: Record<string, string> = { match: "comparison", agent: "tools" };

/** Caso do formato antigo, de antes de o lab ter tipos de caso. */
interface OldCase {
  item_id: string;
  item_name: string;
}

/**
 * Completa e converte um rascunho salvo, para ninguém perder os casos que já escreveu. Votos em
 * classes que não existem mais são apagados: precisam ser refeitos com as novas.
 */
function restoreDraft(saved: Partial<LabDraft>, kinds: LabKind[]): LabDraft {
  const { max_invalid_matches, ...old } = (saved.task ?? {}) as Partial<LabTask> & { max_invalid_matches?: number };
  const id = old.kind ?? "match"; // os primeiros rascunhos não guardavam o tipo
  const kind = kinds.find((k) => k.id === (RENAMED_KINDS[id] ?? id)) ?? kinds[0];
  let task: LabTask = { ...emptyDraft(kind).task, ...old, kind: kind.id };
  if (max_invalid_matches !== undefined) task.max_critical_errors = max_invalid_matches;
  if (id === "match" || Object.keys(task.labels).length === 0) task = withKind(task, kind);

  const known = (v: LabVote | null | undefined): LabVote | null => (v && v.label in task.labels ? v : null);
  const cases = (saved.cases ?? []).map((raw): LabCase => {
    const { item_id, item_name } = raw as unknown as OldCase;
    const c = item_id ? newCase({ id: item_id, text: item_name, context: null }, raw.suite ?? "core") : raw;
    const votes: LabCase["votes"] = [known(c.votes[0]), known(c.votes[1])];
    const kept = c.votes.every((v, i) => Boolean(v) === Boolean(votes[i]));
    return {
      ...c,
      // No tipo antigo o contexto era a unidade do item, não o segundo texto.
      context: id === "match" ? null : c.context,
      group_id: raw.group_id ?? "",
      split: raw.split ?? null,
      evidence: raw.evidence ?? "",
      votes,
      adjudication: kept ? known(c.adjudication) : null,
      adjudication_reason: kept ? c.adjudication_reason : "",
      audit: kept ? c.audit : null,
      synthetic: kept && c.synthetic,
    };
  });
  return { task, cases, corpus: saved.corpus ?? [] };
}

const STORAGE_KEY = "golden-lab";

/** Progresso do lab guardado no navegador, para continuar de onde parou. */
export interface SavedLab {
  draft: LabDraft;
  step: number;
  /** última versão congelada ou aberta no passo 7 */
  version: string | null;
}

export function loadLab(kinds: LabKind[]): SavedLab {
  const start: SavedLab = { draft: emptyDraft(kinds[0]), step: 1, version: null };
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "null") as Partial<SavedLab> | null;
    if (!saved?.draft?.task || !Array.isArray(saved.draft.cases)) return start;
    return { ...start, ...saved, draft: restoreDraft(saved.draft, kinds) };
  } catch {
    return start;
  }
}

export function saveLab(state: SavedLab) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
  } catch {
    /* armazenamento indisponível */
  }
}

/** ID livre com o prefixo pedido: LAB-001, LAB-002... */
export function nextIds(taken: Iterable<string>, count: number, prefix = "LAB"): string[] {
  const used = new Set(taken);
  const ids: string[] = [];
  for (let n = 1; ids.length < count; n += 1) {
    const id = `${prefix}-${String(n).padStart(3, "0")}`;
    if (!used.has(id)) ids.push(id);
  }
  return ids;
}

/** Grupos em ordem alfabética, com os casos e o destino (null se misturado ou indefinido). */
export function groupsOf(cases: LabCase[]) {
  const groups = new Map<string, LabCase[]>();
  for (const c of cases) if (c.group_id) groups.set(c.group_id, [...(groups.get(c.group_id) ?? []), c]);
  return [...groups.entries()]
    .map(([id, members]) => {
      const splits = new Set(members.map((m) => m.split));
      return { id, members, split: splits.size === 1 ? members[0].split : null, mixed: splits.size > 1 };
    })
    .sort((a, b) => a.id.localeCompare(b.id));
}
