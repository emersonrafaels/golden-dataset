import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "./api";
import { NEWS_TOUR, PANEL_TOUR, Tour, TOUR_SEEN_KEY, TOUR_VERSION, type TourStep } from "./components/Tour";
import { ErrorBoundary, Loading, Notice } from "./components/ui";
import { PanelContext, type Focus, type PanelState, type TabId } from "./context";
import { Agents } from "./pages/Agents";
import { GoldenLab } from "./pages/GoldenLab";
import { Home } from "./pages/Home";
import { Tests } from "./pages/Tests";
import type { Agent, LabKind, PanelConfig } from "./types";

const TABS: { id: TabId; label: string }[] = [
  { id: "home", label: "Início" },
  { id: "lab", label: "Golden Lab" },
  { id: "agents", label: "Agentes" },
  { id: "tests", label: "Testes" },
];

/** Aba da rota no hash (`#/<aba>`). */
function tabFromHash(): TabId {
  const id = window.location.hash.replace(/^#\/?/, "").split("?")[0];
  return TABS.find((t) => t.id === id)?.id ?? "home";
}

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
 * Estado do tour guiado: abre sozinho na primeira visita (completo) e depois de uma
 * atualização do painel (só as novidades). Ao fechar, volta para a aba em que a pessoa estava.
 *
 * @param ready Painel carregado (os alvos do tour já podem existir).
 * @param tab Aba atual.
 * @param goTo Troca de aba.
 */
function useTour(ready: boolean, tab: TabId, goTo: (id: TabId) => void) {
  const [steps, setSteps] = useState<TourStep[] | null>(null);
  const [startTab, setStartTab] = useState<TabId>(tab);
  const [labStep, setLabStep] = useState<number | null>(null);

  const start = (tourSteps: TourStep[]) => {
    setStartTab(tab);
    setSteps(tourSteps);
  };

  const show = useCallback(
    (step: TourStep) => {
      setLabStep(step.labStep ?? null);
      if (step.tab) goTo(step.tab);
    },
    [goTo],
  );

  const close = useCallback(() => {
    setSteps(null);
    setLabStep(null);
    goTo(startTab);
    try {
      localStorage.setItem(TOUR_SEEN_KEY, TOUR_VERSION);
    } catch {
      /* armazenamento indisponível */
    }
  }, [goTo, startTab]);

  useEffect(() => {
    if (!ready) return;
    let seen: string | null;
    try {
      seen = localStorage.getItem(TOUR_SEEN_KEY);
    } catch {
      seen = TOUR_VERSION; // sem armazenamento, o tour abriria em toda visita
    }
    if (seen !== TOUR_VERSION) start(seen ? NEWS_TOUR : PANEL_TOUR);
    // Só na carga do painel.
  }, [ready]);

  return { steps, labStep, start, show, close };
}

/** Raiz do painel: carrega a configuração, os tipos de caso e os agentes, e alterna as abas. */
export function App() {
  const [tab, setTab] = useState<TabId>(tabFromHash);
  const [focus, setFocus] = useState<Focus>({});
  const [boot, setBoot] = useState<{ config: PanelConfig; kinds: LabKind[] } | null>(null);
  const [bootError, setBootError] = useState<string | null>(null);
  const [agents, setAgents] = useState<Agent[]>([]);
  const [theme, setTheme] = useTheme();

  const reloadAgents = useCallback(async () => setAgents(await api.agents.all()), []);

  useEffect(() => {
    Promise.all([api.config(), api.lab.kinds(), reloadAgents()])
      .then(([config, kinds]) => setBoot({ config, kinds }))
      .catch((e) => setBootError(e instanceof Error ? e.message : String(e)));
  }, [reloadAgents]);

  useEffect(() => {
    const onHash = () => setTab(tabFromHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const goTo = useCallback((id: TabId, next: Focus = {}) => {
    setFocus(next);
    window.location.hash = `/${id}`;
    setTab(id);
    window.scrollTo({ top: 0 });
  }, []);

  const tour = useTour(boot !== null, tab, goTo);

  const value = useMemo<PanelState | null>(
    () => boot && { ...boot, agents, reloadAgents, goTo, focus, tourLabStep: tour.labStep },
    [boot, agents, reloadAgents, goTo, focus, tour.labStep],
  );

  return (
    <>
      <header className="app-header" inert={tour.steps !== null}>
        <div className="header-inner">
          <div className="brand">
            <svg className="brand-logo" viewBox="0 0 36 36" width={36} height={36} aria-hidden>
              <rect width="36" height="36" fill="var(--accent)" />
              <circle cx="18" cy="18" r="10" fill="none" stroke="#fff" strokeWidth="2.5" />
              <path d="M13.5 18.5l3.2 3.2 6-6.8" fill="none" stroke="#fff" strokeWidth="2.5" />
            </svg>
            <span className="brand-divider" aria-hidden />
            <div>
              <h1>Golden Dataset</h1>
              <small>Construa a base, teste o agente, veja as métricas{boot && <> · v{boot.config.version}</>}</small>
            </div>
          </div>
          <div className="header-meta" data-tour="help">
            {boot && (
              <>
                <a
                  className="btn btn-sm"
                  href="/golden-lab"
                  target="_blank"
                  rel="noreferrer"
                  title="Material oficial do Golden Lab: fundamentos, construção, laboratórios e glossário"
                >
                  📘 Material oficial
                </a>
                <button className="btn btn-sm" onClick={() => tour.start(PANEL_TOUR)} title="Tour guiado pelo painel">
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

      <main inert={tour.steps !== null}>
        {bootError && (
          <Notice kind="error">
            <span>
              Não foi possível carregar o painel: {bootError}. Confira se o servidor está rodando e atualizado: pare o processo
              (Ctrl+C) e rode <code>python main.py</code> de novo.
            </span>
          </Notice>
        )}
        {!bootError && !value && <Loading what="painel" />}
        {value && (
          <PanelContext.Provider value={value}>
            <ErrorBoundary resetKey={tab}>
              {tab === "home" && <Home />}
              {tab === "lab" && <GoldenLab />}
              {tab === "agents" && <Agents />}
              {tab === "tests" && <Tests />}
            </ErrorBoundary>
          </PanelContext.Provider>
        )}
      </main>
      {value && tour.steps && <Tour steps={tour.steps} onNavigate={tour.show} onClose={tour.close} />}
    </>
  );
}
