import { useState } from "react";
import { isEmptyDraft, loadLab, saveLab } from "../components/lab/labMeta";
import { LabTest } from "../components/lab/LabTest";
import { usePanel } from "../context";
import type { LabDraft } from "../types";

/** Aba Testes: roda um agente contra um Golden Dataset congelado e mostra as métricas. */
export function Tests() {
  const { kinds, focus, goTo } = usePanel();
  const [version, setVersion] = useState(focus.version ?? null);

  function derive(draft: LabDraft) {
    const saved = loadLab(kinds);
    if (!isEmptyDraft(saved.draft) && !confirm("Trocar o rascunho atual do Golden Lab pelos casos desta versão?")) return;
    saveLab({ ...saved, draft, step: 1 });
    goTo("lab");
  }

  return (
    <div className="stack" style={{ gap: 20 }}>
      <div className="page-head">
        <div>
          <h2>Testes</h2>
          <p>
            Escolha um Golden Dataset e rode um agente contra ele. Cada resposta é conferida com a referência, e as métricas
            saem por recorte, por classe e caso a caso.
          </p>
        </div>
      </div>
      <section className="card">
        <LabTest version={version} onVersion={setVersion} onDerive={derive} testId={focus.testId} agentId={focus.agentId} />
      </section>
    </div>
  );
}
