import { Component, useEffect, useLayoutEffect, useRef, useState, type ErrorInfo, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { VERDICTS } from "../format";
import type { Verdict } from "../types";

/** Conferência com o gabarito: ícone de status + rótulo. */
export function VerdictBadge({ verdict }: { verdict: Verdict | null | undefined }) {
  if (!verdict) return <span className="muted">—</span>;
  const meta = VERDICTS[verdict];
  const outlined = verdict === "UNLABELED";
  return (
    <span className="verdict">
      <span
        className="verdict-icon"
        aria-hidden
        style={
          outlined
            ? { border: `1.5px dashed ${meta.color}`, color: meta.color, background: "transparent" }
            : { background: meta.color }
        }
      >
        {outlined ? "" : meta.icon}
      </span>
      {meta.label}
    </span>
  );
}

/** Aviso em caixa (informação, erro ou sucesso). */
export function Notice(props: { kind?: "info" | "error" | "good"; children: ReactNode }) {
  const cls = props.kind === "error" ? " notice-error" : props.kind === "good" ? " notice-good" : "";
  return (
    <div className={`notice${cls}`} role={props.kind === "error" ? "alert" : undefined}>
      {props.children}
    </div>
  );
}

/** Indicador de carregamento. */
export const Spinner = () => <span className="spinner" aria-label="carregando" />;

/** Mensagem de carregamento centralizada. */
export function Loading({ what = "dados" }: { what?: string }) {
  return (
    <div className="empty row" style={{ justifyContent: "center" }}>
      <Spinner /> Carregando {what}…
    </div>
  );
}

/** Tooltip que segue o ponteiro; usado pelos gráficos. */
export function useTooltip() {
  const [tip, setTip] = useState<{ x: number; y: number; content: ReactNode } | null>(null);
  const bind = (content: ReactNode) => ({
    onMouseMove: (e: React.MouseEvent) => setTip({ x: e.clientX, y: e.clientY, content }),
    onMouseLeave: () => setTip(null),
  });
  const node = tip ? (
    <div
      className="tooltip"
      style={{
        left: Math.min(tip.x + 14, window.innerWidth - 330),
        top: tip.y + 14,
      }}
    >
      {tip.content}
    </div>
  ) : null;
  return { bind, node };
}

/**
 * Dica (ⓘ) que explica um título: abre ao passar o mouse, ao focar com o teclado ou
 * ao tocar; não dispara o clique do elemento em volta (ex.: ordenar a coluna).
 *
 * @param label Título explicado (para leitores de tela).
 * @param children Texto da dica.
 */
export function InfoTip({ label, children }: { label: string; children: ReactNode }) {
  const ref = useRef<HTMLButtonElement>(null);
  const tipRef = useRef<HTMLSpanElement>(null);
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);
  const show = () => {
    const r = ref.current?.getBoundingClientRect();
    if (!r) return;
    const width = Math.min(300, window.innerWidth - 24);
    setPos({ left: Math.max(12, Math.min(r.left - 12, window.innerWidth - width - 12)), top: r.bottom + 8 });
  };
  const hide = () => setPos(null);

  // Depois de desenhada, se a dica passar da borda de baixo, abre acima do ícone.
  useLayoutEffect(() => {
    const tip = tipRef.current;
    const r = ref.current?.getBoundingClientRect();
    if (!pos || !tip || !r) return;
    const h = tip.offsetHeight;
    if (pos.top + h > window.innerHeight - 8 && r.top - h - 8 >= 8) setPos({ left: pos.left, top: r.top - h - 8 });
  }, [pos]);

  // Fecha ao rolar a página (a dica é fixa na tela e ficaria solta).
  useEffect(() => {
    if (!pos) return;
    window.addEventListener("scroll", hide, true);
    return () => window.removeEventListener("scroll", hide, true);
  }, [pos !== null]);
  return (
    <>
      <button
        ref={ref}
        type="button"
        className="info-tip"
        aria-label={`O que é: ${label}`}
        aria-expanded={pos !== null}
        onMouseEnter={show}
        onMouseLeave={hide}
        onFocus={show}
        onBlur={hide}
        onClick={(e) => {
          e.stopPropagation();
          if (pos) hide();
          else show();
        }}
        onKeyDown={(e) => e.key === "Escape" && hide()}
      >
        i
      </button>
      {/* Portal: fora da tabela, a dica não herda o "nowrap" do título nem é cortada pela rolagem. */}
      {pos &&
        createPortal(
          <span
            ref={tipRef}
            role="tooltip"
            className="tooltip info-tooltip"
            style={{ left: pos.left, top: pos.top, maxWidth: Math.min(300, window.innerWidth - 24) }}
          >
            {children}
          </span>,
          document.body,
        )}
    </>
  );
}

/**
 * Barreira de erro: se uma aba quebrar, mostra o erro e como resolver em vez de deixar
 * a página em branco.
 */
export class ErrorBoundary extends Component<{ children: ReactNode; resetKey?: string }, { error: Error | null }> {
  state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("Erro no painel:", error, info.componentStack);
  }

  componentDidUpdate(prev: { resetKey?: string }) {
    // Trocar de aba limpa o erro.
    if (prev.resetKey !== this.props.resetKey && this.state.error) this.setState({ error: null });
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <Notice kind="error">
        <div className="stack" style={{ gap: 6 }}>
          <b>Esta tela encontrou um erro e não pôde ser exibida.</b>
          <span className="mono small">{this.state.error.message}</span>
          <span>
            Se você atualizou o projeto, o servidor do painel pode estar desatualizado: pare o processo (Ctrl+C) e rode{" "}
            <code>python main.py</code> de novo. Depois, recarregue a página.
          </span>
        </div>
      </Notice>
    );
  }
}
