import { useState } from "react";
import { DataTable, type Column } from "../components/DataTable";
import { LabelEditor } from "../components/LabelEditor";
import { Drawer, Kpi, OutcomeBadge } from "../components/ui";
import { usePanel } from "../context";
import { dateTime, OUTCOME_ORDER, OUTCOMES, pct } from "../format";
import type { BudgetItem, GoldenLabel, Outcome } from "../types";

const outcomeOfLabel = (l: GoldenLabel): Outcome => (l.expected_candidate_type ?? "NOT_FOUND") as Outcome;

/** Gabarito em CSV (mesmas colunas do arquivo em data/golden). */
function toCsv(labels: GoldenLabel[]): string {
  const cols = [
    "item_id",
    "item_name",
    "unit",
    "expected_status",
    "expected_candidate_type",
    "expected_candidate",
    "notes",
    "updated_at",
  ];
  const esc = (v: string | null) => {
    const s = v ?? "";
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  const lines = labels.map((l) =>
    [l.item_id, l.item_name, l.unit, l.expected_status, l.expected_candidate_type, l.expected_candidate, l.notes, l.updated_at]
      .map(esc)
      .join(","),
  );
  return [cols.join(","), ...lines].join("\n") + "\n";
}

/** Aba Gabarito: cobertura do dataset e edição dos rótulos esperados. */
export function Golden() {
  const { items, golden, config, openInPlayground } = usePanel();
  const [editing, setEditing] = useState<BudgetItem | null>(null);
  const [onlyMissing, setOnlyMissing] = useState(false);

  const labels = Object.values(golden).sort((a, b) => a.item_id.localeCompare(b.item_id));
  const datasetIds = new Set(items.map((i) => i.item_id));
  const orphans = labels.filter((l) => !datasetIds.has(l.item_id));
  const labeledInDataset = items.filter((i) => golden[i.item_id]).length;
  const withCandidate = labels.filter((l) => l.expected_candidate).length;
  const byOutcome = OUTCOME_ORDER.map((o) => [o, labels.filter((l) => outcomeOfLabel(l) === o).length] as const).filter(
    ([, n]) => n > 0,
  );

  const rows: BudgetItem[] = [
    ...items,
    ...orphans.map((l) => ({ item_id: l.item_id, item_name: l.item_name, unit: l.unit })),
  ].filter((i) => !onlyMissing || !golden[i.item_id]);

  const columns: Column<BudgetItem>[] = [
    {
      key: "id",
      label: "ID",
      info: "Identificador do item. \"fora do dataset\" = classe real de um item que não está no CSV de entrada atual.",
      value: (item) => item.item_id,
      className: "mono nowrap",
      render: (item) => (
        <>
          {item.item_id}
          {!datasetIds.has(item.item_id) && <div className="cell-sub">fora do dataset</div>}
        </>
      ),
    },
    {
      key: "item",
      label: "Item",
      info: "Descrição e unidade do item do orçamento.",
      value: (item) => `${item.item_name} ${item.unit ?? ""}`,
      render: (item) => (
        <>
          <div className="cell-strong">{item.item_name}</div>
          {item.unit && <div className="cell-sub">{item.unit}</div>}
        </>
      ),
    },
    {
      key: "label",
      label: "Classe real",
      info: (
        <>
          A classe correta do item (a "resposta certa"): o catálogo em que ele deve ser encontrado ou{" "}
          <b>Não encontrado</b>. É com ela que a classe predita pelo pipeline é conferida.
        </>
      ),
      value: (item) => (golden[item.item_id] ? OUTCOMES[outcomeOfLabel(golden[item.item_id])].label : "Sem classe real"),
      filter: "select",
      render: (item) =>
        golden[item.item_id] ? <OutcomeBadge outcome={outcomeOfLabel(golden[item.item_id])} /> : <span className="pill">sem classe real</span>,
    },
    {
      key: "candidate",
      label: "Candidato real",
      info: "Nome técnico exato que o agente deveria devolver. Opcional: sem ele, só a classe é conferida.",
      value: (item) => golden[item.item_id]?.expected_candidate,
      render: (item) => {
        const label = golden[item.item_id];
        return label?.expected_candidate ?? <span className="muted">{label?.expected_status === "FOUND" ? "não informado" : "—"}</span>;
      },
    },
    {
      key: "notes",
      label: "Observação",
      info: "Por que esta é a classe correta (registro de quem a definiu).",
      value: (item) => golden[item.item_id]?.notes,
      className: "small text-2",
      render: (item) => <span style={{ display: "block", maxWidth: 280 }}>{golden[item.item_id]?.notes ?? ""}</span>,
    },
    {
      key: "updated",
      label: "Atualizado",
      info: "Data da última alteração da classe real.",
      value: (item) => golden[item.item_id]?.updated_at,
      filter: "none",
      className: "small muted nowrap",
      render: (item) => (golden[item.item_id]?.updated_at ? dateTime(golden[item.item_id].updated_at!) : ""),
    },
    {
      key: "actions",
      label: "",
      className: "nowrap",
      render: (item) => (
        <>
          <button className="btn btn-sm" onClick={() => setEditing(item)}>
            {golden[item.item_id] ? "Editar" : "Rotular"}
          </button>{" "}
          <button className="btn btn-sm btn-ghost" onClick={() => openInPlayground(item)} title="Testar este item">
            ▶
          </button>
        </>
      ),
    },
  ];

  const download = () => {
    const blob = new Blob([toCsv(labels)], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "golden_labels.csv";
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="stack" style={{ gap: 20 }}>
      <div className="page-head">
        <div>
          <h2>Gabarito (Golden Dataset)</h2>
          <p>
            A resposta correta de cada item (a <b>classe real</b>), definida e revisada por pessoas. É contra ela
            que as classes preditas pelos agentes são conferidas. Gravado em <code>{config.paths.golden_csv}</code>.
          </p>
        </div>
        <button className="btn" onClick={download} disabled={labels.length === 0}>
          ⬇ Baixar CSV
        </button>
      </div>

      <div className="kpis" data-tour="golden-kpis">
        <Kpi
          highlight
          label="Cobertura do dataset"
          value={pct(items.length ? labeledInDataset / items.length : null, 0)}
          sub={`${labeledInDataset} de ${items.length} itens rotulados`}
        />
        <Kpi label="Itens rotulados" value={labels.length} sub={orphans.length ? `${orphans.length} fora do dataset atual` : "todos no dataset"} />
        <Kpi label="Com candidato exato" value={withCandidate} sub="conferem também o nome técnico" />
        <Kpi
          label="Por classe real"
          value={<span style={{ fontSize: 14, fontWeight: 500 }}>{byOutcome.map(([o, n]) => `${OUTCOMES[o].label} ${n}`).join(" · ") || "—"}</span>}
        />
      </div>

      <div className="row">
        <label className="check">
          <input type="checkbox" checked={onlyMissing} onChange={(e) => setOnlyMissing(e.target.checked)} />
          Só itens sem gabarito
        </label>
      </div>

      <DataTable
        label="Gabarito"
        rows={rows}
        columns={columns}
        rowKey={(item) => item.item_id}
        empty="Todos os itens do dataset têm gabarito."
      />

      {editing && (
        <Drawer
          onClose={() => setEditing(null)}
          title={
            <>
              <div className="mono small muted">{editing.item_id}</div>
              <h2 style={{ marginTop: 2 }}>{editing.item_name}</h2>
              <div className="small muted">Unidade: {editing.unit ?? "não informada"}</div>
            </>
          }
        >
          <p className="small muted">
            Dica: use o ▶ (Testar este item) para ver o ranking de cada catálogo antes de decidir a classe real.
          </p>
          <LabelEditor itemId={editing.item_id} itemName={editing.item_name} unit={editing.unit} />
        </Drawer>
      )}
    </div>
  );
}
