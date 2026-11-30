import { useRef, useState } from "react";
import { api } from "../api";
import type { RunManifest } from "../types";
import { Modal, Notice, Spinner } from "./ui";

/** Extensões aceitas (a API lê o formato pela extensão do nome). */
const ACCEPT = ".xlsx,.csv,.json";

/** Conteúdo do arquivo em base64, para ir no corpo JSON da API. */
async function toBase64(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  const chunk = 0x8000; // em blocos: String.fromCharCode estoura a pilha com arquivos grandes
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

/** Tamanho legível (KB ou MB). */
const size = (bytes: number) =>
  bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;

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
 * script, notebook, ambiente…). O arquivo é uma planilha .xlsx, um CSV ou um JSON com as
 * colunas do `inferences.csv`; só `item_id` e `status` são obrigatórios. Não chama o modelo.
 *
 * @param onImported Chamado com a execução gravada (para recarregar e selecioná-la).
 */
export function ImportRun({ onImported }: { onImported: (run: RunManifest) => void }) {
  const [open, setOpen] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);

  const close = () => {
    setOpen(false);
    setFile(null);
    setError(null);
  };

  const pick = (f: File | undefined) => {
    setError(null);
    setFile(f ?? null);
    if (input.current) input.current.value = ""; // permite escolher o mesmo arquivo de novo após corrigi-lo
  };

  const submit = async () => {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const run = await api.importRun(await toBase64(file), file.name);
      close();
      onImported(run);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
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
              <b className="small">Formato: planilha Excel (.xlsx), CSV ou JSON, uma linha por item.</b>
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
                Na planilha, vale a primeira aba, com os nomes das colunas na primeira linha. No CSV, vírgula ou ponto
                e vírgula. No JSON, uma lista de objetos com esses campos (ou <code>{"{"}"items": [...]{"}"}</code>). O{" "}
                <code>inferences.csv</code> gerado pelo <code>main.py</code> já está no formato. Uma execução por
                arquivo.{" "}
                <a className="btn btn-sm btn-ghost" href={api.importTemplateUrl} download="modelo_execucao.xlsx">
                  Baixar modelo (.xlsx)
                </a>
              </p>
            </div>

            <div className="row" style={{ gap: 10 }}>
              <input
                ref={input}
                type="file"
                accept={ACCEPT}
                style={{ display: "none" }}
                onChange={(e) => pick(e.target.files?.[0])}
              />
              <button className="btn" onClick={() => input.current?.click()}>
                Escolher arquivo…
              </button>
              <span className="small muted">
                {file ? (
                  <>
                    <b>{file.name}</b> · {size(file.size)}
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
