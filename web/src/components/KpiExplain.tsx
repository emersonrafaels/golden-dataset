import type { ReactNode } from "react";
import { duration, int, num, OUTCOMES, outcomeOf, pct } from "../format";
import type { Evaluation, ItemEvaluation, Metrics, Outcome, ResultRow } from "../types";
import { DataTable, type Column } from "./DataTable";
import { OutcomeBadge } from "./ui";

/** Indicadores que abrem a explicação do cálculo. */
export type KpiKey =
  | "accuracy"
  | "precision"
  | "recall"
  | "f1"
  | "specificity"
  | "class"
  | "candidate"
  | "calibration"
  | "time"
  | "tokens";

/** Diferença com sinal (ex.: +0,12). */
export const signed = (d: number) => `${d > 0 ? "+" : d < 0 ? "−" : ""}${num(Math.abs(d), 2)}`;

/** Classe "encontrou algo" (qualquer tipo de candidato). */
const isFound = (o: Outcome | null | undefined) => o != null && o !== "NOT_FOUND" && o !== "ERROR";

/** Linha da lista de itens do modal. */
interface ItemLine {
  id: string;
  name: string;
  real: Outcome | null;
  realCandidate: string | null;
  predicted: Outcome;
  predictedCandidate: string | null;
  /** true = conta no numerador; false = só no denominador; null = fora da conta */
  hit: boolean | null;
  /** valor numérico da linha (tempo, tokens), quando o indicador usa um */
  value?: number;
}

/** O que o modal mostra para um indicador. */
interface Explanation {
  title: string;
  what: ReactNode;
  formula: ReactNode;
  items: ItemLine[];
  hitLabel: string;
  missLabel: string;
  outLabel?: string;
  valueColumn?: { label: string; format: (v: number) => string };
  note?: ReactNode;
}

const fromEvaluation = (i: ItemEvaluation, hit: boolean | null): ItemLine => ({
  id: i.item_id,
  name: i.item_name,
  real: i.expected_outcome,
  realCandidate: i.expected_candidate,
  predicted: i.actual_outcome,
  predictedCandidate: i.actual_candidate,
  hit,
});

/** Fórmula com os números desta execução: nome = a ÷ b = resultado. */
function Formula({ name, num: n, den, numLabel, denLabel, result }: {
  name: string;
  num: number;
  den: number;
  numLabel: string;
  denLabel: string;
  result: string;
}) {
  return (
    <div className="formula">
      <div className="formula-line">
        <b>{name}</b> = <span className="frac"><span>{numLabel}</span><span>{denLabel}</span></span>
      </div>
      <div className="formula-line">
        = <span className="frac"><span>{int(n)}</span><span>{int(den)}</span></span> = <b>{result}</b>
      </div>
    </div>
  );
}

/**
 * Monta a explicação de um indicador com os números da execução.
 *
 * @param key Indicador escolhido.
 * @param evaluation Conferência com o gabarito.
 * @param metrics Métricas operacionais.
 * @param rows Linhas da execução (para tempo, tokens e itens com equivalente).
 */
function explain(key: KpiKey, evaluation: Evaluation, metrics: Metrics, rows: ResultRow[]): Explanation {
  const all = evaluation.items;
  const labeled = all.filter((i) => i.verdict !== "UNLABELED");
  const outOfLabel = (i: ItemEvaluation) => (i.verdict === "UNLABELED" ? null : i.verdict === "PASS");
  // Métricas de classe: só a classe conta (o candidato é medido à parte); erro técnico nunca é classe certa.
  const classOk = (i: ItemEvaluation) => i.actual_outcome === i.expected_outcome;
  const fromRow = (r: ResultRow, hit: boolean | null, value?: number): ItemLine => {
    const ev = all.find((i) => i.item_id === r.item_id);
    return {
      id: r.item_id,
      name: r.item_name,
      real: ev?.expected_outcome ?? null,
      realCandidate: ev?.expected_candidate ?? null,
      predicted: outcomeOf(r.status, r.candidate_type),
      predictedCandidate: r.candidate,
      hit,
      value,
    };
  };

  switch (key) {
    case "accuracy":
      return {
        title: "Acurácia",
        what: (
          <p>
            O <b>resultado final</b>: de todos os itens que têm gabarito, em quantos o pipeline acertou{" "}
            <b>a classe e o candidato</b>. Se o gabarito não informa o candidato, basta a classe certa. Erro técnico conta
            como errado. Para saber onde está o erro, compare com o Acerto de classe e o Acerto de candidato.
          </p>
        ),
        formula: (
          <Formula
            name="Acurácia"
            num={evaluation.passed}
            den={evaluation.labeled}
            numLabel="itens que conferem"
            denLabel="itens com gabarito"
            result={pct(evaluation.accuracy)}
          />
        ),
        items: all.map((i) => fromEvaluation(i, outOfLabel(i))),
        hitLabel: "Acertou",
        missLabel: "Errou",
        outLabel: "Sem gabarito (fora da conta)",
      };
    case "precision": {
      const base = labeled.filter((i) => isFound(i.actual_outcome));
      return {
        title: "Precisão",
        what: (
          <p>
            Olha só para os itens em que o pipeline <b>disse que encontrou</b> um equivalente (classe predita LPU, NLPU
            Pricing ou Material Banco). Desses, em quantos a <b>classe</b> está certa de acordo com o gabarito. Mede o
            quanto dá para confiar quando o pipeline diz "encontrei neste catálogo". O candidato é medido à parte, no
            Acerto de candidato.
          </p>
        ),
        formula: (
          <Formula
            name="Precisão"
            num={base.filter(classOk).length}
            den={base.length}
            numLabel="encontrados com a classe certa"
            denLabel="itens que o pipeline disse ter encontrado"
            result={pct(evaluation.found_precision)}
          />
        ),
        items: all.map((i) => fromEvaluation(i, base.includes(i) ? classOk(i) : null)),
        hitLabel: "Encontrou com a classe certa",
        missLabel: "Encontrou, mas a classe está errada",
        outLabel: "Fora da conta (não encontrou ou sem gabarito)",
      };
    }
    case "recall": {
      const base = labeled.filter((i) => isFound(i.expected_outcome));
      return {
        title: "Recall",
        what: (
          <p>
            Olha só para os itens que, pelo gabarito, <b>têm um equivalente</b> a ser encontrado. Desses, quantos o
            pipeline encontrou <b>na classe certa</b>. Mede o quanto o pipeline deixa passar. O candidato é medido à
            parte, no Acerto de candidato.
          </p>
        ),
        formula: (
          <Formula
            name="Recall"
            num={base.filter(classOk).length}
            den={base.length}
            numLabel="encontrados na classe certa"
            denLabel="itens que deviam ser encontrados"
            result={pct(evaluation.found_recall)}
          />
        ),
        items: all.map((i) => fromEvaluation(i, base.includes(i) ? classOk(i) : null)),
        hitLabel: "Encontrou na classe certa",
        missLabel: "Deixou passar ou classe errada",
        outLabel: "Fora da conta (gabarito diz que não há equivalente, ou sem gabarito)",
      };
    }
    case "candidate": {
      const base = labeled.filter((i) => i.candidate_ok != null);
      return {
        title: "Acerto de candidato",
        what: (
          <p>
            Olha só para os itens cujo gabarito informa <b>qual é o candidato correto</b>. Desses, em quantos o pipeline
            escolheu exatamente esse candidato (comparação do nome, sem diferenciar maiúsculas).
          </p>
        ),
        formula: (
          <Formula
            name="Acerto de candidato"
            num={base.filter((i) => i.candidate_ok).length}
            den={base.length}
            numLabel="candidato igual ao do gabarito"
            denLabel="itens com candidato no gabarito"
            result={pct(evaluation.candidate_accuracy)}
          />
        ),
        items: all.map((i) => fromEvaluation(i, i.candidate_ok ?? null)),
        hitLabel: "Mesmo candidato",
        missLabel: "Outro candidato",
        outLabel: "Fora da conta (gabarito sem candidato)",
      };
    }
    case "f1": {
      const inEither = (i: ItemEvaluation) => isFound(i.actual_outcome) || isFound(i.expected_outcome);
      const p = evaluation.found_precision;
      const r = evaluation.found_recall;
      return {
        title: "F1",
        what: (
          <p>
            Junta <b>Precisão</b> e <b>Recall</b> num número só, pela média harmônica. Diferente da média simples, ele só
            fica alto se as duas forem altas: um pipeline que acerta tudo o que encontra mas deixa muita coisa passar (ou o
            contrário) tem F1 baixo. É o indicador mais usado para comparar execuções de um classificador.
          </p>
        ),
        formula: (
          <div className="formula">
            <div className="formula-line">
              <b>F1</b> = 2 ×{" "}
              <span className="frac">
                <span>Precisão × Recall</span>
                <span>Precisão + Recall</span>
              </span>
            </div>
            <div className="formula-line">
              = 2 ×{" "}
              <span className="frac">
                <span>
                  {pct(p)} × {pct(r)}
                </span>
                <span>
                  {pct(p)} + {pct(r)}
                </span>
              </span>{" "}
              = <b>{pct(evaluation.f1)}</b>
            </div>
          </div>
        ),
        items: all.map((i) => fromEvaluation(i, i.verdict !== "UNLABELED" && inEither(i) ? classOk(i) : null)),
        hitLabel: "Classe certa",
        missLabel: "Classe errada",
        outLabel: "Fora da conta (sem equivalente no gabarito nem na predição, ou sem gabarito)",
        note: "Entram os itens que contam na Precisão (o pipeline encontrou) ou no Recall (o gabarito diz que há equivalente).",
      };
    }
    case "specificity": {
      const base = labeled.filter((i) => i.expected_outcome === "NOT_FOUND");
      return {
        title: "Especificidade",
        what: (
          <p>
            Olha só para os itens que, pelo gabarito, <b>não têm equivalente</b> em nenhum catálogo. Desses, em quantos o
            pipeline corretamente não casou nada. É o lado que a Precisão e o Recall não medem: um casamento indevido aqui
            leva um preço de referência errado para o orçamento.
          </p>
        ),
        formula: (
          <Formula
            name="Especificidade"
            num={base.filter(classOk).length}
            den={base.length}
            numLabel="não casou (correto)"
            denLabel="itens sem equivalente no gabarito"
            result={pct(evaluation.specificity)}
          />
        ),
        items: all.map((i) => fromEvaluation(i, base.includes(i) ? classOk(i) : null)),
        hitLabel: "Não casou (correto)",
        missLabel: "Casou indevidamente ou erro",
        outLabel: "Fora da conta (gabarito diz que há equivalente, ou sem gabarito)",
      };
    }
    case "class":
      return {
        title: "Acerto de classe",
        what: (
          <p>
            Em quantos itens a <b>classe predita</b> (LPU, NLPU Pricing, Material Banco ou não encontrado) é igual à
            classe real, <b>sem olhar o candidato</b>. Erro técnico conta como classe errada. Comparado com a Acurácia,
            separa os dois tipos de erro: se o Acerto de classe é alto e a Acurácia não, o pipeline acerta o catálogo mas
            escolhe o candidato errado.
          </p>
        ),
        formula: (
          <Formula
            name="Acerto de classe"
            num={labeled.filter(classOk).length}
            den={labeled.length}
            numLabel="classe predita = classe real"
            denLabel="itens com gabarito"
            result={pct(evaluation.type_accuracy)}
          />
        ),
        items: all.map((i) => fromEvaluation(i, i.verdict === "UNLABELED" ? null : classOk(i))),
        hitLabel: "Classe certa",
        missLabel: "Classe errada",
        outLabel: "Sem gabarito (fora da conta)",
      };
    case "calibration": {
      const scored = (i: ItemEvaluation) => (i.verdict === "PASS" || i.verdict === "FAIL") && i.actual_score != null;
      const passed = evaluation.mean_score_passed;
      const failed = evaluation.mean_score_failed;
      return {
        title: "Calibração da confiança",
        what: (
          <p>
            Compara a <b>confiança média</b> que o LLM deu aos itens que acertou com a que deu aos que errou. Numa confiança
            bem calibrada, os erros vêm com confiança mais baixa, e dá para mandar para revisão humana só os itens de
            confiança baixa. Os erros com confiança <b>alta</b> são os mais perigosos: passam sem ninguém olhar.
          </p>
        ),
        formula: (
          <div className="formula">
            <div className="formula-line">
              <b>Confiança média nos acertos</b> = <b>{num(passed, 2)}</b>
            </div>
            <div className="formula-line">
              <b>Confiança média nos erros</b> = <b>{failed == null ? "sem erros para comparar" : num(failed, 2)}</b>
            </div>
            {passed != null && failed != null && (
              <div className="formula-line">
                <b>Diferença</b> = {num(passed, 2)} − {num(failed, 2)} = <b>{signed(passed - failed)}</b>
                <span className="muted small">(quanto maior, melhor a confiança separa acertos de erros)</span>
              </div>
            )}
          </div>
        ),
        items: all.map((i) => ({
          ...fromEvaluation(i, scored(i) ? i.verdict === "PASS" : null),
          value: i.actual_score ?? undefined,
        })),
        hitLabel: "Acertou",
        missLabel: "Errou",
        outLabel: "Fora da conta (sem confiança, erro técnico ou sem gabarito)",
        valueColumn: { label: "Confiança", format: (v) => num(v, 2) },
        note: "Ordene a coluna Confiança para ver os erros com confiança alta.",
      };
    }
    case "time": {
      const p95 = metrics.p95_latency_ms;
      return {
        title: "Tempo por item",
        what: (
          <p>
            Tempo que cada item levou do início ao fim da cascata. O número grande é o <b>percentil 95</b>: ordenando os
            tempos do menor para o maior, 95% dos itens ficam até esse valor. Ele mostra o tempo "quase sempre", sem se
            deixar levar por um único item muito lento como o máximo faria. A média é a soma dos tempos dividida pelo
            número de itens.
          </p>
        ),
        formula: (
          <div className="formula">
            <div className="formula-line">
              <b>Percentil 95</b> dos {int(metrics.total_items)} tempos = <b>{duration(p95)}</b>
            </div>
            <div className="formula-line">
              <b>Média</b> = soma dos tempos ÷ {int(metrics.total_items)} = <b>{duration(metrics.mean_latency_ms)}</b>
            </div>
          </div>
        ),
        items: rows.map((r) => fromRow(r, r.latency_ms <= p95, r.latency_ms)),
        hitLabel: "Até o percentil 95",
        missLabel: "Acima do percentil 95",
        valueColumn: { label: "Tempo", format: duration },
        note: "Os itens mais lentos aparecem primeiro ao ordenar a coluna Tempo.",
      };
    }
    case "tokens":
      return {
        title: "Tokens do LLM",
        what: (
          <p>
            Tokens são os pedaços de texto que o LLM lê (<b>entrada</b>: o item, os candidatos e as instruções) e escreve
            (<b>saída</b>: a decisão e a justificativa). É o que o provedor cobra. Respostas vindas do cache não gastam
            tokens.
          </p>
        ),
        formula: (
          <div className="formula">
            <div className="formula-line">
              <b>Total</b> = {int(metrics.input_tokens)} entrada + {int(metrics.output_tokens)} saída ={" "}
              <b>{int(metrics.input_tokens + metrics.output_tokens)}</b>
            </div>
          </div>
        ),
        items: rows.map((r) => fromRow(r, null, r.input_tokens + r.output_tokens)),
        hitLabel: "",
        missLabel: "",
        valueColumn: { label: "Tokens", format: (v) => int(v) },
      };
  }
}

/**
 * Conteúdo do modal de um indicador: o que ele mede, a conta com os números desta
 * execução e a lista de itens (quem acertou, quem errou e quem ficou fora da conta).
 */
export function KpiExplain(props: { kpi: KpiKey; evaluation: Evaluation; metrics: Metrics; rows: ResultRow[] }) {
  const ex = explain(props.kpi, props.evaluation, props.metrics, props.rows);
  const resultOf = (l: ItemLine) => (l.hit === true ? ex.hitLabel : l.hit === false ? ex.missLabel : (ex.outLabel ?? ""));
  const hits = ex.items.filter((l) => l.hit === true).length;
  const misses = ex.items.filter((l) => l.hit === false).length;
  const outs = ex.items.filter((l) => l.hit === null).length;
  const showResult = Boolean(ex.hitLabel);

  const columns: Column<ItemLine>[] = [
    { key: "id", label: "ID", value: (l) => l.id, className: "mono nowrap", render: (l) => l.id },
    { key: "item", label: "Item", value: (l) => l.name, render: (l) => <span className="cell-strong">{l.name}</span> },
    {
      key: "real",
      label: "Classe real",
      value: (l) => (l.real ? OUTCOMES[l.real].label : "Sem gabarito"),
      filter: "select",
      render: (l) =>
        l.real ? (
          <>
            <OutcomeBadge outcome={l.real} />
            {l.realCandidate && <div className="cell-sub">{l.realCandidate}</div>}
          </>
        ) : (
          <span className="muted">sem gabarito</span>
        ),
    },
    {
      key: "predicted",
      label: "Classe predita",
      value: (l) => OUTCOMES[l.predicted].label,
      filter: "select",
      render: (l) => (
        <>
          <OutcomeBadge outcome={l.predicted} />
          {l.predictedCandidate && <div className="cell-sub">{l.predictedCandidate}</div>}
        </>
      ),
    },
  ];
  if (ex.valueColumn) {
    const vc = ex.valueColumn;
    columns.push({
      key: "value",
      label: vc.label,
      value: (l) => l.value ?? null,
      className: "num nowrap",
      render: (l) => (l.value != null ? vc.format(l.value) : "—"),
    });
  }
  if (showResult) {
    columns.push({
      key: "result",
      label: "Na conta",
      value: resultOf,
      filter: "select",
      render: (l) => (
        <span className="verdict">
          <span
            className="verdict-icon"
            aria-hidden
            style={
              l.hit === null
                ? { border: "1.5px dashed var(--muted)", background: "transparent" }
                : { background: l.hit ? "var(--good)" : "var(--critical)" }
            }
          >
            {l.hit === null ? "" : l.hit ? "✓" : "✕"}
          </span>
          {resultOf(l)}
        </span>
      ),
    });
  }

  // Quem errou primeiro, depois quem acertou, por último quem ficou fora da conta.
  const order = (l: ItemLine) => (l.hit === false ? 0 : l.hit === true ? 1 : 2);
  const sorted = [...ex.items].sort((a, b) => order(a) - order(b));

  return (
    <div className="stack" style={{ gap: 16 }}>
      {ex.what}
      {ex.formula}
      {showResult && (
        <div className="legend" style={{ marginTop: 0 }}>
          <span className="legend-item">
            <span className="dot" style={{ background: "var(--good)" }} /> {ex.hitLabel} <b>{hits}</b>
          </span>
          <span className="legend-item">
            <span className="dot" style={{ background: "var(--critical)" }} /> {ex.missLabel} <b>{misses}</b>
          </span>
          {outs > 0 && ex.outLabel && (
            <span className="legend-item">
              <span className="dot" style={{ background: "var(--surface-3)" }} /> {ex.outLabel} <b>{outs}</b>
            </span>
          )}
        </div>
      )}
      {ex.note && <p className="small muted">{ex.note}</p>}
      <DataTable label={`Itens: ${ex.title}`} rows={sorted} columns={columns} rowKey={(l) => l.id} />
    </div>
  );
}

/** Título do modal de cada indicador. */
export const KPI_TITLE: Record<KpiKey, string> = {
  accuracy: "Acurácia",
  precision: "Precisão",
  recall: "Recall",
  candidate: "Acerto de candidato",
  f1: "F1",
  specificity: "Especificidade",
  class: "Acerto de classe",
  calibration: "Calibração da confiança",
  time: "Tempo por item",
  tokens: "Tokens do LLM",
};
