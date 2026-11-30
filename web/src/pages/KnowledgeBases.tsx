import { useState } from "react";
import { api } from "../api";
import { DataTable, type Column } from "../components/DataTable";
import { Notice, Spinner } from "../components/ui";
import { usePanel } from "../context";
import { dateTime, num, OUTCOMES } from "../format";
import type { CandidateEval, KnowledgeBaseItem, SearchResult } from "../types";

/** Lista de valores como etiquetas ("—" se vazia). */
const Tags = ({ values }: { values: string[] }) =>
  values.length ? (
    <>
      {values.map((v) => (
        <span className="tag" key={v}>
          {v}
        </span>
      ))}
    </>
  ) : (
    <span className="muted">—</span>
  );

/**
 * Aba Knowledge Bases: as KBs geradas das bases de origem pelo Knowledge Builder,
 * a busca direta nelas (retrieval + regras, sem LLM) e a reconstrução.
 */
export function KnowledgeBases() {
  return (
    <div className="stack" style={{ gap: 20 }}>
      <div className="page-head">
        <div>
          <h2>Bases de itens e Knowledge Bases</h2>
          <p>
            Cada agente consulta a KB do seu catálogo: a base de itens (LPU, Material Banco, NLPU Pricing,
            hoje fictícias em <code>data/sources</code>) enriquecida pelo Knowledge Builder com sinônimos,
            "não confundir com", unidades e dimensões. A busca recupera os candidatos que vão ao agente.
          </p>
        </div>
      </div>
      <SearchPanel />
      <Catalogs />
    </div>
  );
}

/** Busca um texto em todas as KBs e mostra o top-k de cada uma, com as regras do catálogo. */
function SearchPanel() {
  const [query, setQuery] = useState("");
  const [unit, setUnit] = useState("");
  const [results, setResults] = useState<SearchResult[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function search() {
    if (!query.trim()) return;
    setBusy(true);
    setError(null);
    try {
      setResults(await api.search(query.trim(), unit.trim() || null, 5));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card stack" data-tour="kb-search">
      <div className="card-head" style={{ marginBottom: 0 }}>
        <div>
          <h3>Buscar nas bases</h3>
          <p>Busca por palavras e por semelhança de escrita, seguida das regras do catálogo — sem chamar o LLM.</p>
        </div>
      </div>
      <form
        className="row"
        onSubmit={(e) => {
          e.preventDefault();
          void search();
        }}
      >
        <input
          className="input"
          style={{ flex: "1 1 280px" }}
          placeholder="Descrição do item, ex.: aluguel de caçamba para entulho"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <input
          className="input"
          style={{ width: 110 }}
          placeholder="Unidade"
          value={unit}
          onChange={(e) => setUnit(e.target.value)}
        />
        <button className="btn btn-primary" type="submit" disabled={busy || !query.trim()}>
          {busy ? <Spinner /> : "🔎"} Buscar
        </button>
      </form>
      {error && <Notice kind="error">{error}</Notice>}
      {results && (
        <div className="grid grid-3">
          {results.map((r) => (
            <div key={r.agent} className="stack" style={{ gap: 6 }}>
              <div className="row">
                <span className="dot" style={{ background: OUTCOMES[r.candidate_type].color }} />
                <h4 style={{ color: "var(--text)" }}>{r.display_name}</h4>
                <span className="pill">limiar {num(r.threshold, 2)}</span>
              </div>
              {r.candidates.length === 0 ? (
                <p className="small muted">Nenhum candidato com termos em comum.</p>
              ) : (
                <ol className="search-list">
                  {r.candidates.map((c) => (
                    <SearchHit key={c.code} candidate={c} />
                  ))}
                </ol>
              )}
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

/** Um candidato da busca: posição, nome, score da busca e o que as regras disseram. */
function SearchHit({ candidate: c }: { candidate: CandidateEval }) {
  return (
    <li>
      <div className="row" style={{ gap: 6, flexWrap: "nowrap" }}>
        <span className="mono small muted">{c.code}</span>
        <span className="cell-strong" style={{ minWidth: 0 }}>
          {c.technical_name}
        </span>
      </div>
      <div className="small muted">
        busca {num(c.retrieval_score, 2)} (palavras {num(c.lexical_score, 1)} · escrita {num(c.semantic_score, 2)})
        {" · "}
        {c.discard_reason ? (
          <span style={{ color: "var(--critical)" }}>✕ {c.discard_reason}</span>
        ) : (
          <span>
            regras {num(c.score, 2)}
            {c.above_threshold && <b style={{ color: "var(--good-ink)" }}> ✓ acima do limiar</b>}
          </span>
        )}
      </div>
    </li>
  );
}

/** Colunas da tabela de itens de uma KB (ordenáveis e filtráveis). */
const KB_COLUMNS: Column<KnowledgeBaseItem>[] = [
  {
    key: "code",
    label: "Código",
    info: "Código do item na base de origem (data/sources).",
    value: (i) => i.code,
    className: "mono nowrap",
    render: (i) => i.code,
  },
  {
    key: "name",
    label: "Nome técnico",
    info: "Nome do item no catálogo; é o que o agente devolve como candidato.",
    value: (i) => i.technical_name,
    className: "cell-strong",
    render: (i) => i.technical_name,
  },
  {
    key: "unit",
    label: "Unid.",
    info: "Unidades aceitas para este item. Item do orçamento com unidade incompatível é descartado.",
    value: (i) => i.compatible_units.join(", ") || i.unit,
    filter: "select",
    render: (i) => i.compatible_units.join(", ") || i.unit,
  },
  {
    key: "synonyms",
    label: "Sinônimos",
    info: "Outros nomes do mesmo item. Ajudam a busca a achar o item escrito de outra forma.",
    value: (i) => i.synonyms.join("; "),
    render: (i) => <Tags values={i.synonyms} />,
  },
  {
    key: "confuse",
    label: "Não confundir com",
    info: "Itens parecidos, mas diferentes. Um item do orçamento que bate com eles é descartado.",
    value: (i) => i.do_not_confuse_with.join("; "),
    render: (i) => <Tags values={i.do_not_confuse_with} />,
  },
  {
    key: "dimension",
    label: "Dimensão",
    info: "Se a medida (ex.: 44U, 3/4\") precisa bater para ser equivalente.",
    value: (i) => (i.dimension_sensitive ? "sensível" : "não"),
    filter: "select",
    className: "small",
    render: (i) => (i.dimension_sensitive ? `sensível: ${i.dimensions.join(", ")}` : "não"),
  },
  {
    key: "enrichment",
    label: "Enriquecimento",
    info: "Como os campos acima foram gerados: revisado (enriquecimento do LLM validado) ou por regras automáticas.",
    value: (i) => (i.enrichment === "curated" ? "revisado" : "regras"),
    filter: "select",
    className: "small",
    render: (i) => (i.enrichment === "curated" ? "revisado" : "regras"),
  },
];

/** Detalhe de um item da KB (linha expandida). */
function ItemDetail({ item }: { item: KnowledgeBaseItem }) {
  return (
    <dl className="kv">
      <dt>Intenção técnica</dt>
      <dd>{item.technical_intent || "—"}</dd>
      <dt>Tipo</dt>
      <dd>{item.item_type || "—"}</dd>
      <dt>Palavras-chave</dt>
      <dd>
        <Tags values={item.keywords} />
      </dd>
      <dt>Aplicações típicas</dt>
      <dd>
        <Tags values={item.typical_applications} />
      </dd>
      <dt>Query contextual</dt>
      <dd>{item.contextual_query || "—"}</dd>
      <dt>Substituível por outra dimensão</dt>
      <dd>{item.replaceable_by_other_dimension}</dd>
      <dt>Atributos da base</dt>
      <dd className="mono small">
        {Object.entries(item.metadata)
          .map(([k, v]) => `${k}: ${v}`)
          .join(" · ") || "—"}
      </dd>
    </dl>
  );
}

/** Catálogos publicados: proveniência, situação e itens enriquecidos, com reconstrução. */
function Catalogs() {
  const { knowledgeBases, reloadKnowledgeBases } = usePanel();
  const [agent, setAgent] = useState(knowledgeBases[0]?.agent ?? "");
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const kb = knowledgeBases.find((k) => k.agent === agent);
  const { config } = usePanel();
  const type = config.agents.find((a) => a.name === agent)?.candidate_type;

  const q = query.trim().toLowerCase();
  const matches = (item: KnowledgeBaseItem) =>
    !q || [item.code, item.technical_name, ...item.synonyms, ...item.keywords].join(" ").toLowerCase().includes(q);

  async function rebuild() {
    setBusy(true);
    setMessage(null);
    try {
      const summary = await api.rebuildKnowledgeBases();
      await reloadKnowledgeBases();
      setMessage(`KBs reconstruídas: ${summary.map((s) => `${s.agent} (${s.items} itens)`).join(", ")}.`);
    } catch (e) {
      setMessage(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="stack">
      <div className="row" data-tour="kb-catalogs">
        <div className="chips" role="tablist">
          {knowledgeBases.map((k) => {
            const t = config.agents.find((a) => a.name === k.agent)?.candidate_type;
            return (
              <button
                key={k.agent}
                className="chip"
                role="tab"
                aria-pressed={k.agent === agent}
                aria-selected={k.agent === agent}
                onClick={() => setAgent(k.agent)}
              >
                {t && <span className="dot" style={{ background: OUTCOMES[t].color }} />}
                {k.display_name} <span className="count">{k.items.length}</span>
              </button>
            );
          })}
        </div>
        <span className="spacer" />
        <input
          className="input"
          style={{ maxWidth: 260 }}
          placeholder="Filtrar nome, sinônimo, palavra-chave…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <button className="btn" onClick={() => void rebuild()} disabled={busy} title="Roda o Knowledge Builder de novo">
          {busy ? <Spinner /> : "↻"} Reconstruir KBs
        </button>
      </div>
      {message && <Notice>{message}</Notice>}

      {kb && (
        <>
          <dl className="kv small">
            <dt>Catálogo</dt>
            <dd>
              <b>{kb.catalog}</b>
              {type && <> · devolve tipo <b>{type}</b></>}
            </dd>
            <dt>Base de origem</dt>
            <dd>
              <code>{kb.source?.file ?? "—"}</code> · {kb.source?.items ?? "—"} itens
            </dd>
            <dt>KB publicada</dt>
            <dd>
              versão <span className="mono">{kb.version}</span> · {dateTime(kb.built_at)} ·{" "}
              {kb.up_to_date ? "✓ em dia com a base" : "⚠ desatualizada"} ·{" "}
              {kb.items.filter((i) => i.enrichment === "curated").length} revisados (LLM validado),{" "}
              {kb.items.filter((i) => i.enrichment === "rules").length} por regras do mock
            </dd>
          </dl>
          <DataTable
            label={`Itens da KB ${kb.display_name}`}
            rows={kb.items.filter(matches)}
            columns={KB_COLUMNS}
            rowKey={(item) => item.code}
            onRowClick={(item) => setOpen(open === item.code ? null : item.code)}
            rowClassName={(item) => (open === item.code ? "selected" : "")}
            renderAfter={(item) =>
              open === item.code ? (
                <tr>
                  <td colSpan={KB_COLUMNS.length} style={{ background: "var(--surface-2)" }}>
                    <ItemDetail item={item} />
                  </td>
                </tr>
              ) : null
            }
            empty="Nenhum item com esse filtro."
          />
        </>
      )}
    </section>
  );
}
