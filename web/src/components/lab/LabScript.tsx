import { useState } from "react";
import { api, useApi } from "../../api";
import type { LabDraft, LabKit, LabKitFile, LabKitRun } from "../../types";
import { Loading, Notice, Spinner } from "../ui";

const EXIT_LABEL: Record<number, { text: string; tone: string }> = {
  0: { text: "✓ sem pendências", tone: "good" },
  1: { text: "Há pendências: veja a saída", tone: "warn" },
  2: { text: "O script não pôde rodar: veja a saída", tone: "bad" },
};

function save(name: string, content: Blob) {
  const url = URL.createObjectURL(content);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}

/** Arquivo de texto; os CSVs levam BOM para o Excel reconhecer os acentos. */
const saveText = ({ name, content }: LabKitFile) =>
  save(name.split("/").pop() ?? name, new Blob([name.endsWith(".csv") ? "\ufeff" : "", content], { type: "text/plain" }));

function CopyButton({ text, label = "Copiar" }: { text: string; label?: string }) {
  const [state, setState] = useState<"idle" | "done" | "failed">("idle");
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setState("done");
    } catch {
      setState("failed"); // sem permissão ou fora de um contexto seguro
    }
    window.setTimeout(() => setState("idle"), 1600);
  }
  return (
    <button className="btn btn-sm" onClick={() => void copy()} aria-live="polite">
      {{ idle: label, done: "Copiado", failed: "Selecione e copie" }[state]}
    </button>
  );
}

/** Arquivos em abas, com copiar e baixar. */
function Files({ files, label }: { files: LabKitFile[]; label: string }) {
  const [picked, setPicked] = useState(files[0]?.name);
  const file = files.find((f) => f.name === picked) ?? files[0];
  if (!file) return null;
  return (
    <div className="lab-files">
      <div className="row">
        <div className="row lab-file-names" role="group" aria-label={label}>
          {files.map((f) => (
            <button key={f.name} className="btn btn-sm mono" aria-pressed={f === file} onClick={() => setPicked(f.name)}>
              {f.name}
            </button>
          ))}
        </div>
        <span className="spacer" />
        <CopyButton key={file.name} text={file.content} />
        <button className="btn btn-sm" onClick={() => saveText(file)}>
          Baixar
        </button>
      </div>
      <pre className="block lab-code" tabIndex={0} aria-label={file.name}>
        {file.content}
      </pre>
    </div>
  );
}

function KitPanel({ kit, step, draft }: { kit: LabKit; step: number; draft: LabDraft }) {
  const [run, setRun] = useState<{ result: LabKitRun; draft: LabDraft } | null>(null);
  const [busy, setBusy] = useState<"run" | "zip" | null>(null);
  const [error, setError] = useState<string | null>(null);

  const meta = kit.steps.find((s) => s.step === step);
  if (!meta) return null;
  // O passo 1 depende do tipo de caso escolhido no rascunho.
  const commands = meta.commands.map((c) => ({ ...c, command: c.command.replace("{kind}", draft.task.kind) }));
  const files = [meta.script, ...meta.related].flatMap((name) => kit.files.filter((f) => f.name === name));

  async function attempt(kind: "run" | "zip", action: () => Promise<void>) {
    setBusy(kind);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  }

  const exit = run && (EXIT_LABEL[run.result.exit_code] ?? EXIT_LABEL[2]);
  return (
    <div className="stack" style={{ gap: 16 }}>
      <p className="text-2">
        {meta.summary} Os scripts ficam em <code>scripts/golden_lab/</code> e só precisam do Python 3.11 ou mais recente.
      </p>
      <ul className="lab-commands">
        {commands.map((c) => (
          <li key={c.command}>
            <div>
              <code>{c.command}</code>
              <small>{c.purpose}</small>
            </div>
            <CopyButton text={c.command} />
          </li>
        ))}
      </ul>
      <div className="row">
        <button
          className="btn btn-primary"
          disabled={busy !== null}
          onClick={() => void attempt("run", async () => setRun({ result: await api.lab.runScript(step, draft), draft }))}
        >
          {busy === "run" && <Spinner />} Executar com meu rascunho
        </button>
        <button
          className="btn"
          disabled={busy !== null}
          onClick={() => void attempt("zip", async () => save("golden_lab.zip", await api.lab.kit(draft)))}
        >
          {busy === "zip" && <Spinner />} Baixar o kit com meus dados
        </button>
      </div>
      <p className="small muted">
        {step === 7
          ? "Aqui o script congela uma versão descartável do rascunho e testa o sistema de exemplo contra ela. "
          : ""}
        A execução usa uma cópia temporária: o rascunho e as versões do painel não mudam.
      </p>
      {error && <Notice kind="error">{error}</Notice>}
      {run && exit && (
        <section className="stack" style={{ gap: 10 }} aria-label="Resultado da execução">
          <p className={`lab-exit ${exit.tone}`} role="status">
            {exit.text}
            {run.draft !== draft && <span className="muted"> • o rascunho mudou depois desta execução</span>}
          </p>
          <pre className="block lab-code" tabIndex={0} aria-label="Saída do script">
            {run.result.output}
          </pre>
          {run.result.files.length > 0 && (
            <>
              <h4>Arquivos gerados</h4>
              <Files key={run.result.files.map((f) => f.name).join()} files={run.result.files} label="Arquivos gerados" />
            </>
          )}
        </section>
      )}
      <details>
        <summary>Ver o código</summary>
        <Files files={files} label="Arquivos de código" />
      </details>
    </div>
  );
}

/** "Faça este passo em Python": comandos, execução com o rascunho atual, código e kit. */
export function LabScript({ step, draft }: { step: number; draft: LabDraft }) {
  const [open, setOpen] = useState(false);
  return (
    <details className="lab-script" data-tour="lab-script" open={open} onToggle={(e) => e.target === e.currentTarget && setOpen(e.currentTarget.open)}>
      <summary>Faça este passo em Python</summary>
      {open && <KitLoader step={step} draft={draft} />}
    </details>
  );
}

function KitLoader({ step, draft }: { step: number; draft: LabDraft }) {
  const { data, error } = useApi(() => api.lab.scripts());
  if (error) return <Notice kind="error">{error}</Notice>;
  if (!data) return <Loading what="scripts" />;
  return <KitPanel key={step} kit={data} step={step} draft={draft} />;
}
