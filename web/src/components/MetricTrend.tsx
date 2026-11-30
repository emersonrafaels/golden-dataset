import { useEffect, useRef, useState, type ReactNode } from "react";
import { InfoTip } from "./ui";

/** Um ponto da série: uma execução do histórico. */
export interface TrendPoint {
  runId: string;
  value: number | null;
  /** linhas da dica (data, origem, modelo…) */
  detail: ReactNode;
}

const HEIGHT = 76;
const PAD_X = 10;
const PAD_Y = 8;

/**
 * Evolução de uma métrica entre execuções: valor da execução analisada, variação contra
 * a comparada e uma linha (uma série, uma cor) com mira e dica ao passar o mouse.
 * Clicar no gráfico escolhe a execução sob a mira.
 *
 * Execuções em ordem cronológica, igualmente espaçadas (o eixo é a sequência de
 * execuções, não o tempo).
 *
 * @param title Nome da métrica.
 * @param points Valor em cada execução (mais antiga primeiro).
 * @param format Formata um valor para exibição.
 * @param formatDelta Formata a variação (ex.: "+5,0 pp").
 * @param higherIsBetter Se subir é melhor (define a seta de bom/ruim).
 * @param domain Faixa fixa do eixo (ex.: [0, 1] para porcentagens); sem ela, 0 até o máximo.
 * @param selectedId Execução analisada (ponto cheio).
 * @param compareId Execução comparada (ponto vazado).
 * @param onSelect Escolhe a execução clicada.
 */
export function MetricTrend(props: {
  title: string;
  info?: ReactNode;
  points: TrendPoint[];
  format: (v: number | null) => string;
  formatDelta: (d: number) => string;
  higherIsBetter: boolean;
  domain?: [number, number];
  selectedId: string | null;
  compareId: string | null;
  onSelect: (runId: string) => void;
}) {
  const { points, selectedId, compareId } = props;
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(240);
  const [hover, setHover] = useState<number | null>(null);
  const [tipPos, setTipPos] = useState<{ x: number; y: number } | null>(null);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(120, entry.contentRect.width)));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const values = points.map((p) => p.value).filter((v): v is number => v != null);
  const [lo, hi] = props.domain ?? [0, Math.max(1e-9, ...values) * 1.1];
  const x = (i: number) => (points.length === 1 ? width / 2 : PAD_X + (i * (width - 2 * PAD_X)) / (points.length - 1));
  const y = (v: number) => PAD_Y + (1 - (v - lo) / (hi - lo || 1)) * (HEIGHT - 2 * PAD_Y);

  // Linha quebrada onde falta valor (ex.: execução sem gabarito).
  const segments: string[] = [];
  let current = "";
  points.forEach((p, i) => {
    if (p.value == null) {
      if (current) segments.push(current);
      current = "";
      return;
    }
    current += `${current ? "L" : "M"}${x(i).toFixed(1)},${y(p.value).toFixed(1)}`;
  });
  if (current) segments.push(current);

  const selected = points.find((p) => p.runId === selectedId);
  const compared = points.find((p) => p.runId === compareId);
  const delta = selected?.value != null && compared?.value != null ? selected.value - compared.value : null;
  const better = delta == null || Math.abs(delta) < 1e-12 ? null : delta > 0 === props.higherIsBetter;

  const nearest = (clientX: number) => {
    const rect = box.current?.getBoundingClientRect();
    if (!rect || points.length === 0) return null;
    const px = clientX - rect.left;
    let best = 0;
    points.forEach((_, i) => {
      if (Math.abs(x(i) - px) < Math.abs(x(best) - px)) best = i;
    });
    return best;
  };
  const hovered = hover != null ? points[hover] : null;

  return (
    <div className="trend">
      <div className="trend-head">
        <span className="kpi-label">
          {props.title}
          {props.info && (
            <>
              {" "}
              <InfoTip label={props.title}>{props.info}</InfoTip>
            </>
          )}
        </span>
        <span className="row" style={{ gap: 6, alignItems: "baseline" }}>
          <span className="trend-value">{props.format(selected?.value ?? null)}</span>
          {delta != null && (
            <span className={`delta${better === null ? "" : better ? " delta-good" : " delta-bad"}`} title="Variação contra a execução comparada">
              {better === null ? "=" : delta > 0 ? "▲" : "▼"} {props.formatDelta(delta)}
            </span>
          )}
        </span>
      </div>
      <div
        ref={box}
        className="trend-plot"
        onMouseMove={(e) => {
          setHover(nearest(e.clientX));
          setTipPos({ x: e.clientX, y: e.clientY });
        }}
        onMouseLeave={() => {
          setHover(null);
          setTipPos(null);
        }}
        onClick={(e) => {
          const i = nearest(e.clientX);
          if (i != null) props.onSelect(points[i].runId);
        }}
        role="img"
        aria-label={`${props.title} por execução: ${points.map((p) => props.format(p.value)).join(", ")}`}
      >
        <svg width={width} height={HEIGHT} aria-hidden>
          {/* linhas de referência: topo e base do eixo */}
          <line className="trend-grid" x1={0} x2={width} y1={y(hi)} y2={y(hi)} />
          <line className="trend-grid" x1={0} x2={width} y1={y(lo)} y2={y(lo)} />
          {hover != null && <line className="trend-cross" x1={x(hover)} x2={x(hover)} y1={0} y2={HEIGHT} />}
          {segments.map((d) => (
            <path key={d} d={d} className="trend-line" />
          ))}
          {points.map((p, i) =>
            p.value == null ? null : (
              <circle
                key={p.runId}
                cx={x(i)}
                cy={y(p.value)}
                r={p.runId === selectedId || p.runId === compareId || i === hover ? 4.5 : 3}
                className={
                  p.runId === selectedId ? "trend-dot selected" : p.runId === compareId ? "trend-dot compared" : "trend-dot"
                }
              />
            ),
          )}
        </svg>
      </div>
      {hovered && tipPos && (
        <div className="tooltip" style={{ left: Math.min(tipPos.x + 14, window.innerWidth - 300), top: tipPos.y + 14 }}>
          <b>{props.format(hovered.value)}</b>
          <div>{hovered.detail}</div>
          <div className="small" style={{ opacity: 0.75 }}>Clique para analisar esta execução</div>
        </div>
      )}
    </div>
  );
}
