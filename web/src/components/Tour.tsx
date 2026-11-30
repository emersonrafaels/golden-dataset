import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import type { TabId } from "../context";

/** Um passo do tour: a aba a abrir, o elemento a destacar e o texto. */
export interface TourStep {
  /** Aba aberta antes de destacar o alvo (sem aba, mantém a atual). */
  tab?: TabId;
  /** Valor do atributo `data-tour` do elemento destacado; sem alvo, o passo abre centralizado. */
  target?: string;
  title: string;
  body: ReactNode;
}

/** Chave do navegador que marca o tour como visto (não abre sozinho de novo). */
export const TOUR_SEEN_KEY = "panel-tour-seen";

/** Passos do tour guiado pelo painel, na ordem em que são mostrados. */
export const PANEL_TOUR: TourStep[] = [
  {
    title: "Bem-vindo ao painel do Golden Dataset",
    body: (
      <>
        <p>
          Aqui você acompanha e testa o <strong>Verificador Inteligente</strong>: agentes em cascata
          (Material Banco → NLPU Pricing → LPU) procuram nas knowledge bases, o candidato compatível com
          cada item de orçamento.
        </p>
        <p>
          O <strong>gabarito</strong> (Golden Dataset) guarda a resposta correta de cada item (a classe real) e
          mede se os agentes acertam. Esse tour leva cerca de um minuto; use <kbd>←</kbd> <kbd>→</kbd> para navegar e{" "}
          <kbd>Esc</kbd> para sair.
        </p>
      </>
    ),
  },
  {
    target: "tabs",
    title: "As abas do painel",
    body: (
      <p>
        <strong>Visão geral</strong> mostra o último resultado gravado; <strong>Testar item</strong> e{" "}
        <strong>Executar lote</strong> rodam a cascata; <strong>Gabarito</strong> é onde você define e revisa
        a resposta correta de cada item (o Golden Dataset); <strong>Knowledge Bases</strong> mostra as bases que os agentes consultam.
      </p>
    ),
  },
  {
    tab: "overview",
    target: "overview-run",
    title: "Histórico de execuções",
    body: (
      <p>
        A Visão geral mostra as execuções gravadas, sem chamar o modelo: abre na última e você escolhe outra
        para analisar e uma para comparar. Um novo teste se executa na aba <strong>Executar lote</strong> ou com{" "}
        <code>python main.py --run</code>.
      </p>
    ),
  },
  {
    tab: "overview",
    target: "overview-kpis",
    title: "Métricas contra o gabarito",
    body: (
      <p>
        Acurácia, Precisão, Recall, F1, Especificidade, acerto de classe e de candidato e a calibração da
        confiança da execução analisada, calculados só sobre os itens que têm gabarito.{" "}
        <strong>Clique num card</strong> para ver a conta feita e quais itens acertaram ou erraram. Mais
        abaixo, a evolução dessas métricas entre execuções e a estabilidade de cada item.
      </p>
    ),
  },
  {
    tab: "overview",
    target: "overview-items",
    title: "Item a item",
    body: (
      <p>
        Clique num item para ver a justificativa, o modelo e os tokens de cada agente, e para aceitar ou
        corrigir a classe real. Clique no título de uma coluna para ordenar e use a linha de filtros
        abaixo dele; o <strong>i</strong> ao lado de cada título explica a coluna.
      </p>
    ),
  },
  {
    tab: "playground",
    target: "playground-item",
    title: "Testar um item",
    body: (
      <p>
        Escolha um item do dataset ou descreva um item livremente e clique em <strong>Testar</strong>. O
        resultado mostra onde a cascata parou, o ranking da busca, os descartes e o prompt enviado.
      </p>
    ),
  },
  {
    tab: "playground",
    target: "run-params",
    title: "Parâmetros da execução",
    body: (
      <p>
        Provedor e modelo do LLM (escolha da lista ou digite outro em <strong>Outro…</strong>), ordem da
        cascata e limiares de cada agente. Valem só para os testes do painel: o TOML não muda.
      </p>
    ),
  },
  {
    tab: "batch",
    target: "batch-dataset",
    title: "Executar o lote",
    body: (
      <p>
        Roda o dataset inteiro (o CSV configurado ou outro enviado), confere contra o gabarito e compara
        item a item com o resultado gravado. Marque <strong>Gravar como resultado oficial</strong> para
        substituí-lo. O painel pede confirmação antes de gastar tokens.
      </p>
    ),
  },
  {
    tab: "golden",
    target: "golden-kpis",
    title: "O gabarito",
    body: (
      <p>
        Quanto do dataset já tem gabarito. Na tabela abaixo fica a classe real e, quando houver, o
        candidato exato de cada item: edite, remova ou baixe o CSV. Tudo é gravado em{" "}
        <code>data/golden/golden_labels.csv</code>.
      </p>
    ),
  },
  {
    tab: "kb",
    target: "kb-search",
    title: "Buscar nas bases",
    body: (
      <p>
        Teste a busca sem chamar o LLM: veja quais candidatos cada agente receberia para uma descrição
        e quais regras do catálogo os descartariam.
      </p>
    ),
  },
  {
    tab: "kb",
    target: "kb-catalogs",
    title: "Knowledge Bases",
    body: (
      <p>
        Cada base de itens (<code>data/sources</code>) vira uma KB enriquecida com sinônimos, “não confundir
        com”, unidades e dimensões. Escolha a KB aqui, veja abaixo a proveniência e os itens, e use{" "}
        <strong>Reconstruir KBs</strong> quando as bases mudarem.
      </p>
    ),
  },
  {
    target: "help",
    title: "Rever o tour",
    body: (
      <p>
        Pronto! Para rever este tour quando quiser, clique em <strong>🧭 Tour</strong>.
      </p>
    ),
  },
];

const GAP = 12; // distância entre o destaque e o cartão
const PAD = 6; // folga do destaque em volta do elemento
const MARGIN = 16; // margem mínima do cartão até a borda da janela

interface Box {
  top: number;
  left: number;
  width: number;
  height: number;
}

/** Retângulo do elemento com folga, recortado à área visível da janela. */
function spotlightBox(el: Element): Box {
  const r = el.getBoundingClientRect();
  const top = Math.max(r.top - PAD, 0);
  const left = Math.max(r.left - PAD, 0);
  const bottom = Math.min(r.bottom + PAD, window.innerHeight);
  const right = Math.min(r.right + PAD, window.innerWidth);
  return { top, left, width: Math.max(right - left, 0), height: Math.max(bottom - top, 0) };
}

/**
 * Rola a página até o alvo, descontando o cabeçalho fixo: centraliza o alvo na área
 * visível abaixo dele ou, se o alvo for alto, alinha o topo logo abaixo do cabeçalho.
 * Alvos dentro do próprio cabeçalho não precisam de rolagem.
 */
function scrollToTarget(el: Element) {
  const header = document.querySelector(".app-header");
  if (header?.contains(el)) return;
  const headerBottom = header?.getBoundingClientRect().bottom ?? 0;
  const r = el.getBoundingClientRect();
  const visible = window.innerHeight - headerBottom;
  const offset = r.height > visible * 0.6 ? headerBottom + GAP : headerBottom + (visible - r.height) / 2;
  const smooth = !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  window.scrollTo({ top: Math.max(window.scrollY + r.top - offset, 0), behavior: smooth ? "smooth" : "auto" });
}

/**
 * Posição do cartão: abaixo do destaque, senão acima, senão ao lado (direita ou
 * esquerda), senão sobreposto no rodapé da janela.
 */
function cardPosition(box: Box | null, card: { width: number; height: number }) {
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  if (!box) return { top: Math.max((vh - card.height) / 2, MARGIN), left: (vw - card.width) / 2 };
  const left = Math.min(Math.max(box.left, MARGIN), vw - card.width - MARGIN);
  const below = box.top + box.height + GAP;
  if (below + card.height <= vh - MARGIN) return { top: below, left };
  const above = box.top - GAP - card.height;
  if (above >= MARGIN) return { top: above, left };
  const sideTop = Math.min(Math.max(box.top, MARGIN), vh - card.height - MARGIN);
  const right = box.left + box.width + GAP;
  if (right + card.width <= vw - MARGIN) return { top: sideTop, left: right };
  const leftSide = box.left - GAP - card.width;
  if (leftSide >= MARGIN) return { top: sideTop, left: leftSide };
  return { top: Math.max(vh - card.height - MARGIN, MARGIN), left };
}

/**
 * Tour guiado estilo lightbox: escurece o painel, recorta um destaque sobre o elemento
 * de cada passo e mostra um cartão com a explicação e a navegação.
 *
 * Abre a aba de cada passo, rola até o alvo e acompanha rolagem e redimensionamento.
 * Alvo ausente (ex.: ainda não há resultado gravado) abre o passo centralizado.
 * Teclado: ← e → navegam, Esc fecha.
 *
 * @param steps Passos do tour.
 * @param onNavigate Troca de aba pedida por um passo.
 * @param onClose Chamado ao concluir ou pular o tour.
 */
export function Tour({
  steps,
  onNavigate,
  onClose,
}: {
  steps: TourStep[];
  onNavigate: (tab: TabId) => void;
  onClose: () => void;
}) {
  const [index, setIndex] = useState(0);
  const [box, setBox] = useState<Box | null>(null);
  const [cardSize, setCardSize] = useState({ width: 360, height: 220 });
  const target = useRef<Element | null>(null);
  const card = useRef<HTMLDivElement>(null);
  const primary = useRef<HTMLButtonElement>(null);
  const step = steps[index];
  const last = index === steps.length - 1;

  // Abre a aba do passo e espera o alvo aparecer (a aba renderiza depois da troca).
  useEffect(() => {
    if (step.tab) onNavigate(step.tab);
    target.current = null;
    if (!step.target) {
      setBox(null);
      return;
    }
    // O destaque anterior fica onde está até o novo alvo aparecer (e desliza até ele).
    let cancelled = false;
    let tries = 0;
    const find = () => {
      if (cancelled) return;
      const el = document.querySelector(`[data-tour="${step.target}"]`);
      if (!el) {
        if (tries++ < 40) window.setTimeout(find, 50);
        else setBox(null);
        return;
      }
      target.current = el;
      scrollToTarget(el);
      setBox(spotlightBox(el));
    };
    find();
    return () => {
      cancelled = true;
    };
  }, [step, onNavigate]);

  // Acompanha rolagem (inclusive a suave do scrollIntoView) e redimensionamento.
  useEffect(() => {
    let frame = 0;
    const update = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => target.current && setBox(spotlightBox(target.current)));
    };
    window.addEventListener("scroll", update, true);
    window.addEventListener("resize", update);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("scroll", update, true);
      window.removeEventListener("resize", update);
    };
  }, []);

  // Mede o cartão para posicioná-lo sem sair da janela.
  useLayoutEffect(() => {
    const el = card.current;
    if (!el) return;
    const { offsetWidth: width, offsetHeight: height } = el;
    setCardSize((s) => (s.width === width && s.height === height ? s : { width, height }));
  });

  useEffect(() => primary.current?.focus(), [index]);

  const go = useCallback(
    (delta: number) => {
      const next = index + delta;
      if (next >= steps.length) onClose();
      else if (next >= 0) setIndex(next);
    },
    [index, steps.length, onClose],
  );

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      else if (e.key === "ArrowRight") go(1);
      else if (e.key === "ArrowLeft") go(-1);
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [go, onClose]);

  const pos = cardPosition(box, cardSize);

  return (
    <div className="tour" role="dialog" aria-modal="true" aria-labelledby="tour-title">
      {/* Captura os cliques: o painel fica inerte enquanto o tour está aberto. */}
      <div className={`tour-backdrop${box ? "" : " tour-backdrop-dim"}`} />
      {box && <div className="tour-spotlight" style={box} />}
      <div ref={card} className="tour-card" style={pos}>
        <div className="tour-step">
          Passo {index + 1} de {steps.length}
        </div>
        <h3 id="tour-title">{step.title}</h3>
        <div className="tour-body">{step.body}</div>
        <div className="tour-dots" aria-hidden>
          {steps.map((s, i) => (
            <span key={s.title} className={i === index ? "on" : i < index ? "done" : ""} />
          ))}
        </div>
        <div className="tour-actions">
          <button className="btn btn-ghost btn-sm" onClick={onClose}>
            {last ? "Fechar" : "Pular tour"}
          </button>
          <span className="row" style={{ gap: 6 }}>
            {index > 0 && (
              <button className="btn btn-sm" onClick={() => go(-1)}>
                ← Anterior
              </button>
            )}
            <button ref={primary} className="btn btn-primary btn-sm" onClick={() => go(1)}>
              {last ? "Concluir" : index === 0 ? "Começar →" : "Próximo →"}
            </button>
          </span>
        </div>
      </div>
    </div>
  );
}
