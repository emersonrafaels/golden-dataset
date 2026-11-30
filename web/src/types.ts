// Contratos da API do painel (espelham verificador/api/service.py e verificador/models/schemas.py).

export type Status = "FOUND" | "NOT_FOUND" | "ERROR";
export type CandidateType = "MATERIAL_BANCO" | "NLPU_PRICING" | "LPU";
export type Outcome = CandidateType | "NOT_FOUND" | "ERROR";
export type Verdict = "PASS" | "FAIL" | "ERROR" | "UNLABELED";

export interface AgentInfo {
  name: string;
  display_name: string;
  threshold: number;
  candidate_type: CandidateType;
  /** "provedor:modelo" do agente no TOML */
  model: string;
  catalog: string;
  catalog_version: string;
  catalog_items: number;
}

export interface PanelConfig {
  pipeline: { name: string; version: string };
  llm: {
    /** "provedor:modelo" padrão do TOML */
    model: string;
    default_provider: string;
    /** provedores e modelos sugeridos do seletor ([llm.providers]) */
    providers: ProviderChoice[];
    effort: string;
    use_disk_cache: boolean;
    /** variáveis de credencial ausentes para os modelos configurados */
    missing_credentials: string[];
  };
  retrieval: { top_k: number };
  agent_order: string[];
  agents: AgentInfo[];
  paths: {
    input_csv: string;
    output_csv: string;
    golden_csv: string;
    sources_dir: string;
    knowledge_base_dir: string;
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

/** Custo estimado de uma execução (tokens × preço do modelo de cada chamada). */
export interface RunCost {
  usd: number;
  /** em reais, quando [llm] usd_brl está configurado */
  brl: number | null;
  input_tokens: number;
  output_tokens: number;
  by_model: Record<string, number>;
  /** modelos usados sem preço no TOML (fora da soma) */
  unpriced_models: string[];
}

/** Item da fila de um lote em andamento. */
export interface JobItem {
  position: number;
  item_id: string;
  item_name: string;
  unit: string | null;
  /** na fila, analisando, concluído */
  state: "pending" | "running" | "done";
  status?: Status;
  candidate_type?: CandidateType | null;
  candidate?: string | null;
  score?: number | null;
  latency_ms?: number;
  input_tokens?: number;
  output_tokens?: number;
  cost_usd?: number;
  error_message?: string | null;
  executed_agents?: string;
  verdict?: Verdict;
}

/** Estado de um lote em segundo plano (consultado periodicamente pelo painel). */
export interface BatchJob {
  job_id: string;
  status: "running" | "done" | "cancelled" | "failed";
  started_at: string;
  total: number;
  done: number;
  elapsed_ms: number;
  eta_ms: number | null;
  cost_usd: number;
  items: JobItem[];
  error: string | null;
  /** resultado completo, quando o lote termina */
  result: RunResult | null;
}

export interface BudgetItem {
  item_id: string;
  item_name: string;
  unit: string | null;
}

/** Rastro da decisão de um agente: modelo, tokens e candidatos recuperados. */
export interface DecisionTrace {
  model: string | null;
  resolved_model: string | null;
  input_tokens: number;
  output_tokens: number;
  cached: boolean;
  retrieved: string[];
  raw_score: number | null;
}

export interface ResultRow {
  item_id: string;
  item_name: string;
  unit: string | null;
  candidate: string | null;
  candidate_code: string | null;
  score: number | null;
  justification: string | null;
  candidate_type: CandidateType | null;
  status: Status;
  /** vazio (null) em execuções importadas de arquivo sem essa coluna */
  executed_agents: string | null;
  latency_ms: number;
  latency_by_agent_ms: string;
  /** JSON: agente -> DecisionTrace */
  trace_by_agent: string;
  input_tokens: number;
  output_tokens: number;
  pipeline_version: string;
  run_id: string;
  executed_at: string;
  error_message: string | null;
}

export interface Metrics {
  total_items: number;
  found: number;
  not_found: number;
  error: number;
  candidates_by_type: Record<string, number>;
  candidate_found_rate: number;
  mean_latency_ms: number;
  p95_latency_ms: number;
  input_tokens: number;
  output_tokens: number;
}

export interface ItemEvaluation {
  item_id: string;
  item_name: string;
  verdict: Verdict;
  expected_outcome: Outcome | null;
  expected_candidate: string | null;
  actual_outcome: Outcome;
  actual_candidate: string | null;
  actual_score: number | null;
  status_ok: boolean | null;
  type_ok: boolean | null;
  candidate_ok: boolean | null;
}

export interface Evaluation {
  total_results: number;
  labeled: number;
  passed: number;
  failed: number;
  errors: number;
  accuracy: number | null;
  status_accuracy: number | null;
  type_accuracy: number | null;
  candidate_accuracy: number | null;
  found_precision: number | null;
  found_recall: number | null;
  f1: number | null;
  specificity: number | null;
  mean_score_passed: number | null;
  mean_score_failed: number | null;
  outcomes: Outcome[];
  confusion: Record<string, Record<string, number>>;
  items: ItemEvaluation[];
}

/** Metadados de uma execução gravada no histórico (data/output/runs/<pasta>/run.json). */
export interface RunManifest {
  run_id: string;
  executed_at: string;
  /** "main.py", "painel" ou "importado" */
  source: string;
  dataset: string;
  pipeline_version: string;
  agent_order: string[];
  thresholds: Record<string, number>;
  models: Record<string, string>;
  items: number;
  folder: string;
}

/** Execução do histórico com as métricas (avaliadas contra o gabarito atual). */
export interface HistoryRun extends RunManifest {
  metrics: Metrics;
  evaluation: Omit<Evaluation, "items">;
  cost: RunCost;
}

/** Predição de um item em cada execução do histórico. */
export interface HistoryItem {
  item_id: string;
  item_name: string;
  runs: Record<
    string,
    { status: Status; candidate_type: CandidateType | null; candidate: string | null; score: number | null; verdict: Verdict }
  >;
}

export interface History {
  path: string;
  /** mais recente primeiro */
  runs: HistoryRun[];
  items: HistoryItem[];
}

/** Itens que mudaram entre duas execuções. */
export interface RunDiff {
  available: boolean;
  baseline_run_id?: string;
  changed: DiffEntry[];
  new_items: string[];
}

export interface SavedResults {
  available: boolean;
  path: string;
  run?: RunManifest;
  /** CSV gravado no formato antigo (colunas em português): precisa de nova execução */
  outdated_format?: boolean;
  run_id?: string;
  pipeline_version?: string;
  executed_at?: string;
  rows?: ResultRow[];
  metrics?: Metrics;
  evaluation?: Evaluation;
  cost?: RunCost;
}

export interface GoldenLabel {
  item_id: string;
  item_name: string;
  unit: string | null;
  expected_status: Status;
  expected_candidate_type: CandidateType | null;
  expected_candidate: string | null;
  notes: string | null;
  updated_at: string | null;
}

export type LabelInput = Omit<GoldenLabel, "item_id" | "updated_at">;

export interface AgentResponse {
  candidate: string | null;
  candidate_code: string | null;
  score: number | null;
  justification: string | null;
  candidate_type: CandidateType | null;
  status: Status;
}

/** Candidato recuperado da KB e avaliado pelas regras do catálogo. */
export interface CandidateEval {
  code: string;
  technical_name: string;
  unit: string;
  /** posição na busca híbrida (1 = melhor) */
  rank: number;
  /** score RRF normalizado da busca (0 a 1) */
  retrieval_score: number;
  lexical_score: number;
  semantic_score: number;
  /** score léxico das regras do catálogo (0 a 1) */
  score: number;
  rule: string;
  discard_reason: string | null;
  above_threshold: boolean;
}

export interface AgentAnalysis {
  agent: string;
  display_name: string;
  threshold: number;
  candidate_type: CandidateType;
  model: string | null;
  executed_in_cascade: boolean;
  /** resposta do agente (da cascata ou isolada); null se não foi consultado */
  response: { status: Status; justification: string | null; trace: DecisionTrace | null } | null;
  prompt: { system: string; user: string };
  candidates: CandidateEval[];
  discarded: CandidateEval[];
  retrieved: number;
}

export interface CascadeStep {
  agent_name: string;
  status: Status;
  latency_ms: number;
  justification: string | null;
  trace: DecisionTrace | null;
}

export interface TestItemResult {
  item: BudgetItem;
  agent_order: string[];
  final: AgentResponse;
  cascade: CascadeStep[];
  total_latency_ms: number;
  tokens: { input: number; output: number };
  cost: RunCost;
  error_message: string | null;
  analysis: AgentAnalysis[];
  golden: GoldenLabel | null;
  check: ItemEvaluation | null;
}

export interface DiffEntry {
  item_id: string;
  item_name: string;
  fields: Record<string, { before: unknown; after: unknown }>;
}

export interface RunResult {
  run_id: string | null;
  source: string;
  models: Record<string, string>;
  agent_order: string[];
  thresholds: Record<string, number>;
  rows: ResultRow[];
  metrics: Metrics;
  evaluation: Evaluation;
  cost: RunCost;
  diff: RunDiff;
  /** execução gravada no histórico (null quando não foi salva) */
  saved_run: RunManifest | null;
}

/** Item enriquecido pelo Knowledge Builder (os 11 campos + metadados da base). */
export interface KnowledgeBaseItem {
  code: string;
  technical_name: string;
  unit: string;
  technical_intent: string;
  item_type: string;
  synonyms: string[];
  keywords: string[];
  typical_applications: string[];
  do_not_confuse_with: string[];
  compatible_units: string[];
  contextual_query: string;
  dimension_sensitive: boolean;
  replaceable_by_other_dimension: string;
  dimensions: string[];
  metadata: Record<string, string | number>;
  /** "curated" (LLM validado) ou "rules" (regras do mock) */
  enrichment: "curated" | "rules";
}

export interface KnowledgeBaseSummary {
  agent: string;
  catalog: string;
  version: string;
  built_at: string | null;
  builder: string;
  fingerprint: string;
  source: { file: string; sha256: string; items: number } | null;
  items: number;
  curated: number;
  up_to_date: boolean;
}

export interface KnowledgeBase extends Omit<KnowledgeBaseSummary, "items"> {
  display_name: string;
  items: KnowledgeBaseItem[];
}

export interface SearchResult {
  agent: string;
  display_name: string;
  candidate_type: CandidateType;
  threshold: number;
  candidates: CandidateEval[];
}

/** Ordem, limiares e LLM que o painel aplica sobre o TOML nos testes. */
export interface RunParams {
  agent_order: string[];
  thresholds: Record<string, number>;
  /** provedor escolhido (id de [llm.providers]) */
  provider: string;
  /** id do modelo no provedor, sem o prefixo "provedor:" ("" = ainda não informado) */
  model: string;
}
