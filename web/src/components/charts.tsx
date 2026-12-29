import { useTooltip } from "./ui";

interface MatrixClass {
  id: string;
  label: string;
}

/** Matriz real × predito para qualquer conjunto de classes. */
export function ConfusionTable(props: {
  rows: MatrixClass[];
  cols: MatrixClass[];
  count: (real: string, predicted: string) => number;
  note?: string;
}) {
  const { rows, cols, count } = props;
  const { bind, node } = useTooltip();
  const max = Math.max(1, ...rows.flatMap((r) => cols.map((c) => count(r.id, c.id))));
  const step = (n: number) => (n === 0 ? 0 : Math.max(1, Math.ceil((n / max) * 5)));

  return (
    <div style={{ overflowX: "auto" }}>
      <table className="confusion">
        <thead>
          <tr>
            <th />
            <th colSpan={cols.length} className="axis-title" style={{ textAlign: "center" }}>
              Classe predita →
            </th>
          </tr>
          <tr>
            <th className="axis-title">Classe real ↓</th>
            {cols.map((c) => (
              <th key={c.id} style={{ textAlign: "center" }}>
                {c.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <th>{r.label}</th>
              {cols.map((c) => {
                const n = count(r.id, c.id);
                const hit = r.id === c.id;
                const s = step(n);
                return (
                  <td
                    key={c.id}
                    className={`cell${hit ? " diag" : ""}`}
                    style={{ background: `var(--seq-${s})`, color: `var(--seq-ink-${s})` }}
                    {...bind(
                      <>
                        <div>
                          Real <b>{r.label}</b>
                        </div>
                        <div>
                          Predito <b>{c.label}</b>
                        </div>
                        <div>
                          {n} {n === 1 ? "caso" : "casos"} {hit ? "(predito igual ao real: acerto)" : "(divergência)"}
                        </div>
                      </>,
                    )}
                  >
                    {n}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="small muted" style={{ marginTop: 8 }}>
        Diagonal contornada = predito igual ao real (acertos). {props.note}
      </p>
      {node}
    </div>
  );
}
