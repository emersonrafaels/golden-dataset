import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import { AdjudicateStep, LabelStep, RubricStep, SampleStep, SplitStep, TaskStep } from "../components/lab/LabSteps";
import { LabScript } from "../components/lab/LabScript";
import { LabTest } from "../components/lab/LabTest";
import { emptyDraft, isEmptyDraft, LAB_STEPS, loadLab, saveLab, withKind, type SavedLab } from "../components/lab/labMeta";
import { Notice, Spinner } from "../components/ui";
import { usePanel } from "../context";
import type { LabAudit, LabDraft, LabKind } from "../types";

const AUDIT_DELAY_MS = 300;

/**
 * Aba Golden Lab: constrói um Golden Dataset em sete passos (as sete decisões do material
 * oficial), congela uma versão e testa um agente contra ela.
 */
export function GoldenLab() {
  const { kinds, tourLabStep } = usePanel();
  const [{ draft, step: savedStep, version }, setState] = useState<SavedLab>(() => loadLab(kinds));
  // O tour mostra outros passos sem mexer em onde a pessoa parou.
  const step = tourLabStep ?? savedStep;
  const [audit, setAudit] = useState<LabAudit | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const sequence = useRef(0);
  const heading = useRef<HTMLHeadingElement>(null);

  const setDraft = (next: LabDraft) => setState((s) => ({ ...s, draft: next }));
  const goStep = (n: number) => {
    setState((s) => ({ ...s, step: n }));
    setError(null);
    // Leva o teclado e a leitura de tela ao passo novo.
    window.setTimeout(() => {
      heading.current?.focus({ preventScroll: true });
      // Em tela estreita a lista de passos fica acima do conteúdo: vai direto ao título.
      if (window.innerWidth <= 960) heading.current?.scrollIntoView({ block: "start" });
      else window.scrollTo({ top: 0 });
    });
  };

  const setVersion = useCallback((v: string) => setState((s) => ({ ...s, version: v })), []);

  useEffect(() => saveLab({ draft, step: savedStep, version }), [draft, savedStep, version]);

  // O servidor audita o rascunho a cada mudança; só a resposta mais recente vale.
  useEffect(() => {
    const id = ++sequence.current;
    const timer = window.setTimeout(() => {
      api.lab
        .audit(draft)
        .then((a) => id === sequence.current && (setAudit(a), setError(null)))
        .catch((e) => id === sequence.current && setError(e instanceof Error ? e.message : String(e)));
    }, AUDIT_DELAY_MS);
    return () => window.clearTimeout(timer);
  }, [draft]);

  const empty = isEmptyDraft(draft);
  const kind = kinds.find((k) => k.id === draft.task.kind) ?? kinds[0];
  // Trocar o tipo muda as classes: votos feitos com as antigas deixam de valer.
  const changeKind = (next: LabKind) => {
    const judged = draft.cases.some((c) => c.votes[0] || c.votes[1]);
    if (judged && !confirm(`Mudar para ${next.name}? Os votos, decisões e pareceres serão apagados; os casos ficam.`)) return;
    setDraft({
      ...draft,
      task: withKind(draft.task, next),
      cases: draft.cases.map((c) => ({
        ...c,
        votes: [null, null],
        adjudication: null,
        adjudication_reason: "",
        audit: null,
        synthetic: false,
      })),
    });
  };
  const replaceDraft = (next: LabDraft, question: string) => {
    if (!empty && !confirm(question)) return;
    setDraft(next);
    goStep(1);
  };

  async function loadExample() {
    try {
      replaceDraft(await api.lab.example(kind.id), `Trocar o rascunho atual pelo exemplo de ${kind.name}? O que você preencheu será perdido.`);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  async function freeze() {
    setBusy(true);
    setError(null);
    try {
      const frozen = await api.lab.freeze(draft);
      setState((s) => ({ ...s, version: frozen.version }));
      goStep(7);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const meta = LAB_STEPS[step - 1];
  const issuesOf = (n: number) => audit?.issues.filter((i) => i.step === n) ?? [];
  const issues = issuesOf(step);
  const names = new Map(draft.cases.map((c) => [c.id, c.text]));
  const props = { draft, audit, kind, onChange: setDraft };

  return (
    <div className="stack" style={{ gap: 20 }}>
      <div className="page-head">
        <div>
          <h2>Golden Lab</h2>
          <p>
            Construa um Golden Dataset passo a passo, para qualquer tarefa de IA, e teste um agente contra ele. Os passos seguem
            as sete decisões do{" "}
            <a href="/golden-lab" target="_blank" rel="noreferrer">
              material oficial
            </a>{" "}
            e também rodam em Python, com scripts que você pode levar para os seus projetos.
          </p>
        </div>
        <div className="row">
          <button className="btn" onClick={() => void loadExample()}>
            Carregar o exemplo de {kind.name}
          </button>
          {!empty && (
            <button
              className="btn btn-ghost"
              onClick={() => replaceDraft(emptyDraft(kind), "Começar do zero? O rascunho será apagado; as versões congeladas ficam.")}
            >
              Começar do zero
            </button>
          )}
        </div>
      </div>

      {empty && step < 7 && (
        <Notice>
          <span>
            Primeira vez? Escolha a tarefa e <b>carregue o exemplo</b>: casos já rotulados, com conflito e auditoria para
            você resolver até congelar. Ou preencha os passos com os seus casos.
          </span>
        </Notice>
      )}

      <div className="lab-layout">
        <ol className="lab-steps" data-tour="lab-steps">
          {LAB_STEPS.map((s) => {
            const pending = issuesOf(s.n).length;
            const status = s.n === 7 || !audit || empty ? "" : pending ? `${pending} a resolver` : "✓ pronto";
            return (
              <li key={s.n}>
                <button aria-current={s.n === step ? "step" : undefined} onClick={() => goStep(s.n)}>
                  <span className="lab-step-n">{s.n}</span>
                  <span>
                    <b>{s.title}</b>
                    {status && <small className={pending ? "" : "ok"}>{status}</small>}
                  </span>
                </button>
              </li>
            );
          })}
        </ol>

        <section className="card stack" style={{ gap: 20 }} aria-labelledby="lab-title">
          <header className="stack" style={{ gap: 6 }}>
            <h2 id="lab-title" ref={heading} tabIndex={-1} style={{ outline: "none", scrollMarginTop: 180 }}>
              {meta.title}
            </h2>
            <p className="text-2 lab-lead">{meta.lead}</p>
            <p className="small muted">
              No material oficial:{" "}
              {meta.material.map((m, i) => (
                <span key={m.slug}>
                  {i > 0 && ", "}
                  <a href={`/golden-lab#${m.slug}`} target="_blank" rel="noreferrer">
                    {m.label}
                  </a>
                </span>
              ))}
            </p>
          </header>

          {step === 1 && <TaskStep {...props} kinds={kinds} onKind={changeKind} />}
          {step === 2 && <SampleStep {...props} />}
          {step === 3 && <RubricStep {...props} />}
          {step === 4 && <LabelStep {...props} />}
          {step === 5 && <AdjudicateStep {...props} />}
          {step === 6 && <SplitStep {...props} />}
          {step === 7 && (
            <LabTest
              version={version}
              onVersion={setVersion}
              onDerive={(d) => replaceDraft(d, "Trocar o rascunho atual pelos casos desta versão?")}
            />
          )}

          <LabScript step={step} draft={draft} />

          {error && <Notice kind="error">{error}</Notice>}
          {step < 7 && (
            <footer className="lab-footer">
              {!empty && issues.length > 0 && (
                <details>
                  <summary>
                    {issues.length === 1 ? "1 ponto a resolver neste passo" : `${issues.length} pontos a resolver neste passo`}
                  </summary>
                  <ul>
                    {issues.map((i, k) => (
                      <li key={k}>
                        {i.case_id && <b>{names.get(i.case_id) || i.case_id}: </b>}
                        {i.message}
                      </li>
                    ))}
                  </ul>
                </details>
              )}
              <div className="row">
                {step > 1 && (
                  <button className="btn" onClick={() => goStep(step - 1)}>
                    Voltar
                  </button>
                )}
                <span className="spacer" />
                {step < 6 && (
                  <button className="btn btn-primary" onClick={() => goStep(step + 1)}>
                    Continuar: {LAB_STEPS[step].title.toLowerCase()}
                  </button>
                )}
                {step === 6 && (
                  <>
                    {audit && !audit.ready && <span className="small muted">Resolva os controles que falharam para congelar.</span>}
                    <button className="btn btn-primary" disabled={busy || !audit?.ready} onClick={() => void freeze()}>
                      {busy && <Spinner />} Congelar versão
                    </button>
                  </>
                )}
              </div>
            </footer>
          )}
        </section>
      </div>
    </div>
  );
}
