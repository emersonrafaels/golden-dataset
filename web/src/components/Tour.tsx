import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import type { TabId } from "../context";

/** Um passo do tour: a aba a abrir, o elemento a destacar e o texto. */
export interface TourStep {
  /** Aba aberta antes de destacar o alvo (sem aba, mantém a atual). */
  tab?: TabId;
  /** Valor do atributo `data-tour` do elemento destacado; sem alvo, o passo abre centralizado. */
  target?: string;
  /** Passo do Golden Lab mostrado enquanto este passo está aberto (não muda o progresso salvo). */
  labStep?: number;
  /** Entra também no tour de novidades, para quem já viu uma versão anterior. */
  isNew?: boolean;
  title: string;
  body: ReactNode;
}

/** Chave do navegador com a última versão do tour já vista (ela não abre sozinha de novo). */
export const TOUR_SEEN_KEY = "panel-tour-seen";

/**
 * Versão do tour. Ao mudar o painel, aumente-a e marque com `isNew` só os passos novos: quem
 * já viu a versão anterior recebe, uma vez, o tour de novidades.
 */
export const TOUR_VERSION = "3";

/** Passos do tour guiado pelo painel, na ordem em que são mostrados. */
export const PANEL_TOUR: TourStep[] = [
  {
    title: "Bem-vindo ao Golden Dataset",
    body: (
      <>
        <p>
          Aqui você <strong>constrói um Golden Dataset</strong>, a base com a resposta certa de cada caso, e depois{" "}
          <strong>testa um agente de IA</strong> contra ela para ver as métricas.
        </p>
        <p>
          O tour leva cerca de dois minutos. Use <kbd>←</kbd> <kbd>→</kbd> para navegar e <kbd>Esc</kbd> para sair.
        </p>
      </>
    ),
  },
  {
    tab: "home",
    target: "flow",
    isNew: true,
    title: "Três etapas",
    body: (
      <p>
        Construa a base no <strong>Golden Lab</strong>, configure um agente em <strong>Agentes</strong> e meça em{" "}
        <strong>Testes</strong>. O Início mostra o que você já tem em cada etapa.
      </p>
    ),
  },
  {
    tab: "home",
    target: "tasks",
    isNew: true,
    title: "Para qualquer tarefa",
    body: (
      <p>
        Classificação, vários rótulos, níveis, comparação, entidades, busca, resumo e outras. Cada tarefa traz as
        métricas que fazem sentido para ela. Clique numa para começar o Golden Lab já configurado.
      </p>
    ),
  },
  {
    tab: "lab",
    target: "lab-steps",
    labStep: 1,
    title: "Golden Lab: sete passos",
    body: (
      <p>
        Da definição da tarefa ao dataset congelado. Cada passo mostra o que falta resolver e aponta para a tela do{" "}
        <strong>material oficial</strong> que explica o porquê. O rascunho fica salvo neste navegador.
      </p>
    ),
  },
  {
    tab: "lab",
    target: "lab-kinds",
    labStep: 1,
    title: "Escolha o tipo de caso",
    body: (
      <p>
        O tipo define as classes de partida e como a resposta é conferida; você ajusta as classes logo abaixo. Para
        aprender fazendo, clique em <strong>Carregar o exemplo</strong>, no alto da página: há um para cada tipo.
      </p>
    ),
  },
  {
    tab: "lab",
    target: "lab-script",
    labStep: 1,
    title: "Os mesmos passos em Python",
    body: (
      <p>
        Todo passo traz o comando e o código. Abra esta seção para executar o script com o seu rascunho ou{" "}
        <strong>baixar o kit com os seus dados</strong> e reusar em outros projetos.
      </p>
    ),
  },
  {
    tab: "agents",
    target: "agent-form",
    isNew: true,
    title: "Configure um agente",
    body: (
      <p>
        Uma tarefa, um modelo e instruções, que já vêm preenchidas para você ajustar. As classes, os rótulos e os
        documentos não entram aqui: vêm do Golden Dataset em que ele é testado.
      </p>
    ),
  },
  {
    tab: "agents",
    target: "agent-try",
    isNew: true,
    title: "Experimente antes de medir",
    body: (
      <p>
        Veja a resposta do agente para um caso, ou só <strong>o que seria enviado</strong> ao modelo, sem custo. Dá para
        testar um ajuste antes de salvar.
      </p>
    ),
  },
  {
    tab: "tests",
    target: "lab-test",
    isNew: true,
    title: "Teste e veja as métricas",
    body: (
      <p>
        Escolha o Golden Dataset congelado e rode o agente: o painel pede confirmação antes de gastar tokens. Saem o
        acerto com intervalo, precisão, recall e F1 por classe, o custo e uma decisão. A <strong>linha de base</strong>,
        sem LLM, mostra o piso a superar.
      </p>
    ),
  },
  {
    target: "help",
    title: "Sempre à mão",
    body: (
      <p>
        <strong>📘 Material oficial</strong> abre os fundamentos do Golden Dataset, com laboratórios e glossário.{" "}
        <strong>🧭 Tour</strong> mostra este passo a passo completo quando você quiser.
      </p>
    ),
  },
];

/** Tour curto de quem já viu uma versão anterior: só o que entrou desde então. */
export const NEWS_TOUR: TourStep[] = [
  {
    title: "O painel mudou",
    body: (
      <p>
        Agora ele serve para qualquer tarefa de IA: você constrói o Golden Dataset, <strong>cria um agente</strong> para a
        tarefa e vê as métricas dele. Conheça as novidades em um minuto; <kbd>Esc</kbd> sai.
      </p>
    ),
  },
  ...PANEL_TOUR.filter((s) => s.isNew),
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
  const vw = document.documentElement.clientWidth; // sem a barra de rolagem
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
 * Alvo ausente abre o passo centralizado.
 * Teclado: ← e → navegam, Esc fecha. Ao fechar, o foco volta para onde estava.
 *
 * @param steps Passos do tour.
 * @param onNavigate Mostra a aba (e o passo do Golden Lab) que o passo pede; referência estável.
 * @param onClose Chamado ao concluir ou pular o tour.
 */
export function Tour({
  steps,
  onNavigate,
  onClose,
}: {
  steps: TourStep[];
  onNavigate: (step: TourStep) => void;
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
    onNavigate(step);
    target.current = null;
    if (!step.target) {
      setBox(null);
      return;
    }
    // O destaque anterior desliza até o novo alvo; se ele demora, o cartão vai para o centro.
    let cancelled = false;
    let tries = 0;
    const find = () => {
      if (cancelled) return;
      const el = document.querySelector(`[data-tour="${step.target}"]`);
      if (!el) {
        if (tries++ === 8) setBox(null);
        if (tries < 60) window.setTimeout(find, 50);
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

  // Acompanha rolagem (inclusive a suave), redimensionamento e conteúdo que carrega depois.
  useEffect(() => {
    let frame = 0;
    const update = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => target.current && setBox(spotlightBox(target.current)));
    };
    window.addEventListener("scroll", update, true);
    window.addEventListener("resize", update);
    const content = new ResizeObserver(update);
    content.observe(document.body);
    return () => {
      cancelAnimationFrame(frame);
      content.disconnect();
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

  // Guarda o foco antes de o painel ficar inerte e o devolve ao fechar.
  const previous = useRef<HTMLElement | null>(null);
  useLayoutEffect(() => {
    previous.current = document.activeElement as HTMLElement | null;
  }, []);
  useEffect(() => () => previous.current?.focus({ preventScroll: true }), []);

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
      {/* Captura os cliques; o painel atrás fica inerte (ver App) enquanto o tour está aberto. */}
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
