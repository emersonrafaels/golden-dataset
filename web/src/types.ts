// Contratos da API do painel (espelham verificador/api, verificador/golden e verificador/task_agents).

export type Verdict = "PASS" | "FAIL" | "ERROR" | "UNLABELED";

export interface PanelConfig {
  version: string;
  llm: {
    /** "provedor:modelo" padrão do TOML */
    model: string;
    default_provider: string;
    /** reais por dólar; 0 mostra o custo só em dólar */
    usd_brl: number;
    /** provedores e modelos sugeridos do seletor ([llm.providers]) */
    providers: ProviderChoice[];
  };
}

/** Provedor oferecido no seletor do painel. */
export interface ProviderChoice {
  id: string;
  label: string;
  /** ids sugeridos, sem o prefixo "provedor:" */
  models: string[];
  /** dica do campo de modelo digitado */
  model_hint: string;
  credentials: string[];
  missing_credentials: string[];
  /** US$ por milhão de tokens, por id de modelo */
  pricing: Record<string, { input: number; output: number }>;
}

// -- Agentes (espelha verificador/task_agents) --------------------------------------------

export interface Agent {
  /** vazio até ser salvo */
  id: string;
  name: string;
  /** tipo de caso, o mesmo dos Golden Datasets que ele responde */
  kind: string;
  /** "provedor:modelo" */
  model: string;
  instructions: string;
  /** exemplos da memória enviados com cada caso */
  examples: number;
  use_rubric: boolean;
  updated_at: string | null;
}

/** Um caso avulso para o agente; sem `version`, vale o exemplo do tipo. */
export interface TryRequest {
  agent: Agent;
  version: string | null;
  text: string;
  context: string;
}

export interface PromptPreview {
  system: string;
  user: string;
  /** JSON Schema da resposta exigida do modelo */
  schema: unknown;
}

export interface TryResult {
  label: string;
  answer: string;
  sources: string;
  detail: string;
  usage: LabUsage;
}

/** Teste de um agente em segundo plano (consultado periodicamente pelo painel). */
export interface TestJob {
  version: string;
  kind: string;
  split: LabSplit;
  agent_id: string;
  agent_name: string;
  model: string;
  job_id: string;
  status: "running" | "done" | "cancelled" | "failed";
  started_at: string;
  total: number;
  done: number;
  elapsed_ms: number;
  eta_ms: number | null;
  items: TestJobItem[];
  error: string | null;
  /** relatório gravado, quando o teste termina */
  report: LabTestReport | null;
}

export interface TestJobItem {
  id: string;
  text: string;
  state: "pending" | "running" | "done";
  label?: string;
  answer?: string;
  /** null: caso fora da nota */
  ok?: boolean | null;
  error?: string | null;
  latency_ms?: number;
}

// -- Golden Lab (espelha verificador/golden/lab.py e lab_store.py) ----------------------

export type LabSplit = "dev" | "memory" | "holdout";
export type LabSuite = "core" | "challenge";

/** Tipo de caso (classificação, busca, resumo...), como em `scripts/golden_lab/genai_eval.py`. */
export interface LabKind {
  id: string;
  name: string;
  summary: string;
  scorer: "exact" | "scale" | "set" | "ranking" | "checklist" | "fields" | "steps";
  labels: Record<string, string>;
  negative_label: string | null;
  abstain_label: string | null;
  critical_label: string | null;
  question: string;
  unit_of_analysis: string;
  critical_error: string;
  text_name: string;
  context_name: string;
  /** como se chama a referência; "" se a classe basta */
  answer_name: string;
  answer_hint: string;
  /** documentos, ferramentas, rótulos ou tipos de entidade; "" se o tipo não usa */
  corpus_name: string;
  pass_rule: string;
  critical_rule: string;
  metrics: Record<string, string>;
  /** o que é cada linha da tabela de precisão e recall (classe, rótulo, tipo de entidade...) */
  table_name: string;
  /** o segundo texto é parte do caso (comparação) */
  context_required: boolean;
  /** instruções de partida de um agente deste tipo */
  prompt: string;
  rubric: string;
}

/** Julgamento de um revisor: a classe e, quando ela pede, a referência. */
export interface LabVote {
  label: string;
  answer: string | null;
}

export interface LabTask {
  kind: string;
  question: string;
  unit_of_analysis: string;
  critical_error: string;
  rubric: string;
  owner: string;
  /** acerto mínimo no núcleo representativo (0 a 1) */
  min_accuracy: number;
  max_critical_errors: number;
  /** classe -> descrição; nos níveis, a ordem é a própria escala, do mais baixo ao mais alto */
  labels: Record<string, string>;
  /** classe que recusa */
  negative_label: string | null;
  /** classe fora da nota */
  abstain_label: string | null;
  /** classe que não pode ser perdida */
  critical_label: string | null;
  /** posições avaliadas na busca */
  top_k: number;
}

/** Item da base de apoio: documento, ferramenta, rótulo ou tipo de entidade. */
export interface LabDocument {
  id: string;
  text: string;
}

export interface LabCase {
  id: string;
  /** entrada do sistema: texto, pergunta, mensagem, documento... */
  text: string;
  context: string | null;
  /** referência sugerida por quem criou o caso */
  proposal: string;
  suite: LabSuite;
  group_id: string;
  split: LabSplit | null;
  evidence: string;
  /** revisor A e revisor B */
  votes: [LabVote | null, LabVote | null];
  adjudication: LabVote | null;
  adjudication_reason: string;
  /** parecer do auditor nos casos sorteados */
  audit: boolean | null;
  /** votos do exemplo didático */
  synthetic: boolean;
}

export interface LabDraft {
  task: LabTask;
  cases: LabCase[];
  corpus: LabDocument[];
}

/** Arquivo de texto do kit de scripts (`scripts/golden_lab/`) ou gerado por ele. */
export interface LabKitFile {
  name: string;
  content: string;
}

export interface LabKit {
  steps: {
    step: number;
    script: string;
    summary: string;
    commands: { command: string; purpose: string }[];
    /** outros arquivos de código que o passo usa */
    related: string[];
  }[];
  files: LabKitFile[];
}

/** Execução de um passo: 0 sem pendências, 1 com pendências, 2 erro de uso. */
export interface LabKitRun {
  step: number;
  commands: string[];
  exit_code: number;
  output: string;
  files: LabKitFile[];
}

export interface LabIssue {
  control: string;
  step: number;
  message: string;
  case_id: string | null;
}

export interface LabAudit {
  ready: boolean;
  controls: { id: string; name: string; rule: string; observed: string; ok: boolean }[];
  issues: LabIssue[];
  agreement: {
    n: number;
    observed: number | null;
    expected: number | null;
    kappa: number | null;
    /** F1 médio dos itens da referência, quando a classe é a mesma */
    items: number | null;
  };
  audit_sample: string[];
  /** casos em que os dois votos diferem */
  conflicts: string[];
}

export interface LabVersionSummary {
  version: string;
  /** versão alterada depois de congelada (hash divergente) */
  error: string | null;
  kind?: string;
  question?: string;
  owner?: string;
  frozen_at?: string;
  sha256?: string;
  cases?: number;
  tests?: number;
}

export interface LabSuiteResult {
  n: number;
  passed: number;
  accuracy: number | null;
  low: number | null;
  high: number | null;
  /** médias das medidas do tipo (ex.: recall, mrr) */
  metrics: Record<string, number>;
  /** precisão, recall e F1 por classe, rótulo ou tipo de entidade */
  table: LabTableRow[];
}

export interface LabTableRow {
  name: string;
  support: number;
  precision: number | null;
  recall: number | null;
  f1: number | null;
}

/** Consumo de um teste com LLM. */
export interface LabUsage {
  calls: number;
  /** respostas do cache em disco, sem custo */
  cached: number;
  input_tokens: number;
  output_tokens: number;
  /** média das chamadas feitas */
  latency_ms: number | null;
  /** null: algum modelo sem preço configurado */
  cost_usd: number | null;
}

export interface LabTestItem {
  id: string;
  text: string;
  context: string;
  suite: LabSuite;
  expected: { label: string; answer: string };
  predicted: { label: string; answer: string; sources: string };
  /** null: caso de abstenção, fora da nota */
  ok: boolean | null;
  critical: boolean;
  metrics: Record<string, number>;
  notes: string[];
  detail: string;
}

export interface LabTestReport {
  test_id: string;
  version: string;
  split: LabSplit;
  method: "baseline" | "agent" | "upload";
  system: string;
  /** o agente como estava no teste */
  agent: Agent | null;
  /** LLM que julgou o conteúdo, se houve */
  judge_model: string | null;
  executed_at: string;
  /** null em desenvolvimento: só o holdout decide */
  decision: "APPROVED" | "BLOCKED" | "COLLECT_MORE" | null;
  reasons: string[];
  cases_needed: number | null;
  suites: Record<LabSuite, LabSuiteResult>;
  critical_errors: number;
  technical_errors: number;
  abstained_total: number;
  abstained_accepted: number;
  usage: LabUsage | null;
  items: LabTestItem[];
}

/** Teste na lista de todas as versões: sem os casos, com a tarefa a que pertence. */
export interface TestSummary extends Omit<LabTestReport, "items"> {
  kind: string;
  question: string;
}

export interface LabVersion extends LabDraft {
  version: string;
  frozen_at: string;
  sha256: string;
  audit: LabAudit;
  path: string;
  tests: LabTestReport[];
}
