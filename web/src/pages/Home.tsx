import type { ReactNode } from "react";
import { api, useApi } from "../api";
import { decisionText } from "../components/lab/TestReport";
import { emptyDraft, isEmptyDraft, loadLab, saveLab, SPLITS } from "../components/lab/labMeta";
import { Loading, Notice } from "../components/ui";
import { usePanel } from "../context";
import { count, dateTime, pct } from "../format";
import type { LabKind } from "../types";

const RECENT = 8;

function FlowStep(props: { n: number; title: string; text: string; status: string; action: ReactNode }) {
  return (
    <li className="card">
      <span className="lab-step-n">{props.n}</span>
      <div className="stack" style={{ gap: 8, justifyItems: "start" }}>
        <h3>{props.title}</h3>
        <p className="text-2">{props.text}</p>
        <p className="small muted">{props.status}</p>
        {props.action}
      </div>
    </li>
  );
}

/** Aba Início: o caminho da base às métricas, os tipos de tarefa e o que já foi feito. */
export function Home() {
  const { kinds, agents, goTo } = usePanel();
  const versions = useApi(() => api.lab.versions());
  const tests = useApi(() => api.lab.tests());
  const kindName = (id?: string) => kinds.find((k) => k.id === id)?.name ?? id;
  const datasets = versions.data?.filter((v) => !v.error) ?? [];

  /** Abre o Golden Lab já no tipo de tarefa, sem apagar um rascunho em andamento por engano. */
  function start(kind: LabKind) {
    const saved = loadLab(kinds);
    if (saved.draft.task.kind !== kind.id) {
      const question = `Começar um rascunho de ${kind.name}? O rascunho atual, de ${kindName(saved.draft.task.kind)}, será apagado; as versões congeladas ficam.`;
      if (!isEmptyDraft(saved.draft) && !confirm(question)) return;
      saveLab({ ...saved, draft: emptyDraft(kind), step: 1 });
    }
    goTo("lab");
  }

  return (
    <div className="stack" style={{ gap: 28 }}>
      <div className="page-head">
        <div>
          <h2>Da base às métricas</h2>
          <p>
            Um Golden Dataset guarda a resposta certa de cada caso. Com ele, você descobre se um agente de IA acerta, onde erra e
            se uma mudança melhorou ou piorou.
          </p>
        </div>
      </div>

      <ol className="flow" data-tour="flow">
        <FlowStep
          n={1}
          title="Construa o Golden Dataset"
          text="Sete passos: tarefa, amostra, rubrica, rótulos de dois revisores, decisão, separação e teste."
          status={versions.data ? count(datasets.length, "versão congelada", "versões congeladas") : " "}
          action={
            <button className="btn btn-primary" onClick={() => goTo("lab")}>
              Abrir o Golden Lab
            </button>
          }
        />
        <FlowStep
          n={2}
          title="Configure um agente"
          text="Uma tarefa, um modelo e instruções. Experimente num caso avulso antes de medir."
          status={count(agents.length, "agente salvo", "agentes salvos")}
          action={
            <button className="btn" onClick={() => goTo("agents")}>
              {agents.length ? "Ver os agentes" : "Criar um agente"}
            </button>
          }
        />
        <FlowStep
          n={3}
          title="Teste e veja as métricas"
          text="O agente responde aos casos reservados e você recebe acerto, precisão, recall, F1, custo e uma decisão."
          status={tests.data ? count(tests.data.length, "teste feito", "testes feitos") : " "}
          action={
            <button className="btn" onClick={() => goTo("tests")}>
              Testar um agente
            </button>
          }
        />
      </ol>

      <section className="stack">
        <div>
          <h3>Qual é a tarefa do seu agente?</h3>
          <p className="small muted">Cada tarefa tem um exemplo pronto e as métricas que fazem sentido para ela.</p>
        </div>
        <ul className="task-grid" data-tour="tasks">
          {kinds.map((k) => (
            <li key={k.id}>
              <button onClick={() => start(k)}>
                <b>{k.name}</b>
                <span>{k.summary}</span>
                <small>{["Acerto", ...Object.values(k.metrics)].join(", ")}</small>
              </button>
            </li>
          ))}
        </ul>
      </section>

      {(versions.error || tests.error) && <Notice kind="error">{versions.error ?? tests.error}</Notice>}
      {versions.loading && <Loading what="versões e testes" />}

      {datasets.length > 0 && (
        <section className="stack">
          <h3>Seus Golden Datasets</h3>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Versão</th>
                  <th>Tarefa</th>
                  <th>Pergunta</th>
                  <th className="num">Casos</th>
                  <th className="num">Testes</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {datasets.map((v) => (
                  <tr key={v.version}>
                    <td className="cell-strong">{v.version}</td>
                    <td>{kindName(v.kind)}</td>
                    <td className="text-2">{v.question}</td>
                    <td className="num">{v.cases}</td>
                    <td className="num">{v.tests}</td>
                    <td>
                      <button className="btn btn-sm" onClick={() => goTo("tests", { version: v.version })}>
                        Testar
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {tests.data && tests.data.length > 0 && (
        <section className="stack">
          <h3>Testes recentes</h3>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Sistema</th>
                  <th>Tarefa</th>
                  <th>Conjunto</th>
                  <th>Decisão</th>
                  <th className="num">Núcleo</th>
                  <th className="num">Desafio</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {tests.data.slice(0, RECENT).map((t) => (
                  <tr key={t.version + t.test_id}>
                    <td>
                      <div className="cell-strong">{t.system}</div>
                      <div className="cell-sub">{dateTime(t.executed_at)}</div>
                    </td>
                    <td>
                      {kindName(t.kind)} <span className="muted">· {t.version}</span>
                    </td>
                    <td>{SPLITS[t.split].label}</td>
                    <td className="nowrap">{decisionText(t.decision)}</td>
                    <td className="num">{pct(t.suites.core.accuracy, 0)}</td>
                    <td className="num">{pct(t.suites.challenge.accuracy, 0)}</td>
                    <td>
                      <button className="btn btn-sm" onClick={() => goTo("tests", { version: t.version, testId: t.test_id })}>
                        Abrir
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
