import { useRef, useState } from "react";
import { api } from "../api";
import type { RunManifest } from "../types";
import { Modal, Notice, Spinner } from "./ui";

/** Exemplo mínimo de arquivo aceito (vai no modal e no download do modelo). */
const SAMPLE_CSV = `item_id,item_name,status,candidate_type,candidate,score
ORC-001,"Rack 19"" 44U para sala online",FOUND,MATERIAL_BANCO,"Rack padrão 19"" 44U",0.95
ORC-011,Taxa de mobilização especial,NOT_FOUND,,,
`;

/** Colunas do arquivo e o que cada uma significa. */
const COLUMNS: { name: string; required?: boolean; text: string }[] = [
  { name: "item_id", required: true, text: "ID do item (o mesmo do gabarito, para a conferência)" },
  { name: "status", required: true, text: "FOUND (encontrado), NOT_FOUND (não encontrado) ou ERROR (erro técnico)" },
  { name: "candidate_type", text: "classe predita: LPU, NLPU_PRICING ou MATERIAL_BANCO; obrigatória quando FOUND" },
  { name: "candidate", text: "nome do candidato escolhido (para o acerto de candidato)" },
  { name: "score", text: "confiança de 0 a 1 (para a calibração)" },
  { name: "item_name, unit", text: "descrição e unidade do item" },
  { name: "run_id, executed_at", text: "identificador e data da execução; sem eles, um ID novo e a data do envio" },
  { name: "latency_ms, input_tokens, output_tokens", text: "tempo e tokens; sem eles, ficam zerados" },
];

/**
 * Botão + modal para levar ao histórico uma execução feita fora do painel (outro
 * script, notebook, ambiente…). O arquivo é um CSV no formato do `inferences.csv`;
 * só `item_id` e `status` são obrigatórios. Não chama o modelo.
 *
 * @param onImported Chamado com a execução gravada (para recarregar e selecioná-la).
 */
export function ImportRun({ onImported }: { onImported: (run: RunManifest) => void }) {
  const [open, setOpen] = useState(false);
  const [file, setFile] = useState<{ name: string; text: string; lines: number } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);

  const close = () => {
    setOpen(false);
    setFile(null);
    setError(null);
  };

  const pick = async (f: File | undefined) => {
    setError(null);
    if (!f) return setFile(null);
    const text = await f.text();
    const lines = text.split(/\r?\n/).filter((l) => l.trim()).length - 1;
    setFile({ name: f.name, text, lines: Math.max(0, lines) });
  };

  const submit = async () => {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const run = await api.importRun(file.text, file.name);
      close();
      onImported(run);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const downloadSample = () => {
    const url = URL.createObjectURL(new Blob([SAMPLE_CSV], { type: "text/csv;charset=utf-8" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = "modelo_execucao.csv";
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <>
      <button className="btn" onClick={() => setOpen(true)} title="Enviar o resultado de uma execução feita fora do painel">
        ⤒ Importar execução
      </button>
      {open && (
        <Modal title="Importar execução feita fora do painel" onClose={close}>
          <div className="stack" style={{ gap: 14 }}>
            <p>
              Envie o resultado de uma execução feita em outro lugar (outro script, notebook ou ambiente). Ela entra no
              histórico como origem <b>arquivo</b> e passa a ser conferida contra o gabarito, comparada com as demais e
              mostrada na Evolução, como qualquer execução. Nada é reexecutado: o modelo não é chamado.
            </p>

            <div>
              <b className="small">Formato: CSV (vírgula ou ponto e vírgula), uma linha por item.</b>
              <table className="import-columns">
                <tbody>
                  {COLUMNS.map((c) => (
                    <tr key={c.name}>
                      <td className="mono nowrap">
                        {c.name}
                        {c.required && <span className="required"> obrigatória</span>}
                      </td>
                      <td>{c.text}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="small muted" style={{ marginTop: 6 }}>
                O <code>inferences.csv</code> gerado pelo <code>main.py</code> já está nesse formato. Uma execução por
                arquivo.{" "}
                <button type="button" className="btn btn-sm btn-ghost" onClick={downloadSample}>
                  Baixar modelo
                </button>
              </p>
            </div>

            <div className="row" style={{ gap: 10 }}>
              <input
                ref={input}
                type="file"
                accept=".csv,text/csv"
                style={{ display: "none" }}
                onChange={(e) => void pick(e.target.files?.[0])}
              />
              <button className="btn" onClick={() => input.current?.click()}>
                Escolher arquivo…
              </button>
              <span className="small muted">
                {file ? (
                  <>
                    <b>{file.name}</b> · {file.lines} {file.lines === 1 ? "linha" : "linhas"}
                  </>
                ) : (
                  "nenhum arquivo escolhido"
                )}
              </span>
            </div>

            {error && (
              <Notice kind="error">
                <b>O arquivo não pôde ser importado:</b> {error}
              </Notice>
            )}

            <div className="row" style={{ justifyContent: "flex-end", gap: 8 }}>
              <button className="btn btn-ghost" onClick={close}>
                Cancelar
              </button>
              <button className="btn btn-primary" disabled={!file || busy} onClick={() => void submit()}>
                {busy && <Spinner />} Importar para o histórico
              </button>
            </div>
          </div>
        </Modal>
      )}
    </>
  );
}
