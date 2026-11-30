import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "./api";
import itauLogo from "./assets/itau.png";
import { PANEL_TOUR, Tour, TOUR_SEEN_KEY } from "./components/Tour";
import { ErrorBoundary, Loading, Notice } from "./components/ui";
import { defaultParams, PanelContext, type PanelState, type TabId } from "./context";
import { Batch } from "./pages/Batch";
import { Golden } from "./pages/Golden";
import { KnowledgeBases } from "./pages/KnowledgeBases";
import { Overview } from "./pages/Overview";
import { Playground } from "./pages/Playground";
import type { BudgetItem, CandidateType, GoldenLabel, KnowledgeBase, PanelConfig, RunParams } from "./types";

const TABS: { id: TabId; label: string }[] = [
  { id: "overview", label: "Visão geral" },
  { id: "playground", label: "Testar item" },
  { id: "batch", label: "Executar lote" },
  { id: "golden", label: "Gabarito" },
  { id: "kb", label: "Knowledge Bases" },
];

/** Rota no hash: `#/<aba>?id=<item_id>` (o id abre o item no playground). */
const parseHash = () => {
  const [path, query = ""] = window.location.hash.replace(/^#\/?/, "").split("?");
  const id = path as TabId;
  return {
    tab: TABS.some((t) => t.id === id) ? id : ("overview" as TabId),
    itemId: new URLSearchParams(query).get("id"),
  };
};
const tabFromHash = (): TabId => parseHash().tab;

type Theme = "auto" | "light" | "dark";

/** Tema do painel (sistema, claro ou escuro), lembrado no navegador. */
function useTheme() {
  const [theme, setTheme] = useState<Theme>(() => {
    try {
      return (localStorage.getItem("panel-theme") as Theme) || "auto";
    } catch {
      return "auto";
    }
  });
  useEffect(() => {
    const root = document.documentElement;
    if (theme === "auto") root.removeAttribute("data-theme");
    else root.setAttribute("data-theme", theme);
    try {
      localStorage.setItem("panel-theme", theme);
    } catch {
      /* armazenamento indisponível */
    }
  }, [theme]);
  return [theme, setTheme] as const;
}

/**
 * Estado do tour guiado: abre sozinho na primeira visita e, ao fechar, volta para a
 * aba em que a pessoa estava.
 *
 * @param ready Painel carregado (os alvos do tour já podem existir).
 * @param tab Aba atual.
 * @param goTo Troca de aba.
 */
function useTour(ready: boolean, tab: TabId, goTo: (id: TabId) => void) {
  const [open, setOpen] = useState(false);
  const [startTab, setStartTab] = useState<TabId>(tab);

  const start = useCallback(() => {
    setStartTab(tab);
    setOpen(true);
  }, [tab]);

  const close = useCallback(() => {
    setOpen(false);
    goTo(startTab);
    try {
      localStorage.setItem(TOUR_SEEN_KEY, "1");
    } catch {
      /* armazenamento indisponível */
    }
  }, [goTo, startTab]);

  useEffect(() => {
    if (!ready) return;
    let seen = false;
    try {
      seen = localStorage.getItem(TOUR_SEEN_KEY) === "1";
    } catch {
      seen = true; // sem armazenamento, o tour abriria em toda visita
    }
    if (!seen) start();
    // Só na carga do painel.
  }, [ready]);

  return { open, start, close };
}

interface Boot {
  config: PanelConfig;
  knowledgeBases: KnowledgeBase[];
  items: BudgetItem[];
}

/** Raiz do painel: carrega configuração, KBs, dataset e gabarito, e alterna as abas. */
export function App() {
  const [tab, setTab] = useState<TabId>(tabFromHash);
  const [boot, setBoot] = useState<Boot | null>(null);
  const [bootError, setBootError] = useState<string | null>(null);
  const [golden, setGolden] = useState<Record<string, GoldenLabel>>({});
  const [params, setParams] = useState<RunParams | null>(null);
  const [playgroundItem, setPlaygroundItem] = useState<(BudgetItem & { autorun?: boolean }) | null>(null);
  const [theme, setTheme] = useTheme();

  const reloadGolden = useCallback(async () => {
    const { labels } = await api.golden();
    setGolden(Object.fromEntries(labels.map((l) => [l.item_id, l])));
  }, []);

  const reloadKnowledgeBases = useCallback(async () => {
    const knowledgeBases = await api.knowledgeBases();
    setBoot((current) => (current ? { ...current, knowledgeBases } : current));
  }, []);

  useEffect(() => {
    Promise.all([api.config(), api.knowledgeBases(), api.dataset().catch(() => ({ path: "", items: [] })), reloadGolden()])
      .then(([config, knowledgeBases, dataset]) => {
        setBoot({ config, knowledgeBases, items: dataset.items });
        setParams(defaultParams(config));
        const { itemId } = parseHash();
        const linked = itemId ? dataset.items.find((i) => i.item_id === itemId) : undefined;
        if (linked) {
          // Link direto (#/playground?id=…): só preenche; abrir o painel não chama o modelo.
          setPlaygroundItem({ ...linked, autorun: false });
          setTab("playground");
        }
      })
      .catch((e) => setBootError(e instanceof Error ? e.message : String(e)));
  }, [reloadGolden]);

  useEffect(() => {
    const onHash = () => setTab(tabFromHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const [focusRunId, setFocusRunId] = useState<string | null>(null);

  const goTo = useCallback((id: TabId) => {
    window.location.hash = `/${id}`;
    setTab(id);
  }, []);

  const tour = useTour(boot !== null && params !== null, tab, goTo);

  const value = useMemo<PanelState | null>(() => {
    if (!boot || !params) return null;
    const catalogNames = {} as Record<CandidateType, string[]>;
    for (const kb of boot.knowledgeBases) {
      const type = boot.config.agents.find((a) => a.name === kb.agent)?.candidate_type;
      if (type) catalogNames[type] = kb.items.map((i) => i.technical_name);
    }
    return {
      ...boot,
      catalogNames,
      golden,
      reloadGolden,
      reloadKnowledgeBases,
      params,
      setParams,
      playgroundItem,
      openInPlayground: (item) => {
        setPlaygroundItem({ ...item, autorun: true });
        goTo("playground");
      },
      goTo,
      focusRunId,
      openRunInOverview: (runId) => {
        setFocusRunId(runId);
        goTo("overview");
      },
      clearFocusRun: () => setFocusRunId(null),
    };
  }, [boot, params, golden, reloadGolden, reloadKnowledgeBases, playgroundItem, goTo, focusRunId]);

  return (
    <>
      <header className="app-header">
        <div className="header-inner">
          <div className="brand">
            <img className="brand-logo" src={itauLogo} alt="Itaú" width={36} height={36} />
            <span className="brand-divider" aria-hidden />
            <div>
              <h1>Golden Dataset</h1>
              <small>
                Verificador Inteligente · Match Contextual{boot && <> · v{boot.config.pipeline.version}</>}
              </small>
            </div>
          </div>
          <div className="header-meta">
            {boot && (
              <>
                <button className="btn btn-sm" data-tour="help" onClick={tour.start} title="Tour guiado pelo painel">
                  🧭 Tour
                </button>
              </>
            )}
            <select
              className="input"
              style={{ width: "auto", padding: "3px 6px", fontSize: 12 }}
              value={theme}
              onChange={(e) => setTheme(e.target.value as Theme)}
              aria-label="Tema"
            >
              <option value="auto">Tema: sistema</option>
              <option value="light">Tema: claro</option>
              <option value="dark">Tema: escuro</option>
            </select>
          </div>
        </div>
        <div className="header-sub">
          <div className="header-sub-inner">
            <nav className="tabs" role="tablist" aria-label="Seções" data-tour="tabs">
              {TABS.map((t) => (
                <button key={t.id} className="tab" role="tab" aria-selected={tab === t.id} onClick={() => goTo(t.id)}>
                  {t.label}
                </button>
              ))}
            </nav>
          </div>
        </div>
      </header>

      <main>
        {bootError && (
          <Notice kind="error">
            Não foi possível falar com a API: {bootError}. Ela está rodando? <code>python -m verificador.api</code>
          </Notice>
        )}
        {!bootError && !value && <Loading what="painel" />}
        {value && !Array.isArray(value.config.llm.providers) && (
          <Notice kind="error">
            <span>
              <b>O servidor do painel está desatualizado.</b> Esta tela é de uma versão mais nova do que o servidor em
              execução, e algumas funções (como a escolha de provedor e modelo) não vão funcionar. Pare o processo
              (Ctrl+C) e rode <code>python main.py</code> de novo.
            </span>
          </Notice>
        )}
        {value && (
          <PanelContext.Provider value={value}>
            <ErrorBoundary resetKey={tab}>
              {tab === "overview" && <Overview />}
              {tab === "playground" && <Playground />}
              {tab === "batch" && <Batch />}
              {tab === "golden" && <Golden />}
              {tab === "kb" && <KnowledgeBases />}
            </ErrorBoundary>
          </PanelContext.Provider>
        )}
      </main>
      {value && tour.open && <Tour steps={PANEL_TOUR} onNavigate={goTo} onClose={tour.close} />}
    </>
  );
}
