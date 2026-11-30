import { useEffect, useId, useState } from "react";
import { api } from "../api";
import { usePanel } from "../context";
import { dateTime, OUTCOMES } from "../format";
import type { CandidateType, GoldenLabel, LabelInput, Outcome } from "../types";
import { Notice, Spinner } from "./ui";

const EXPECTED: Outcome[] = ["MATERIAL_BANCO", "NLPU_PRICING", "LPU", "NOT_FOUND"];

interface Suggestion {
  outcome: Outcome;
  candidate: string | null;
}

/**
 * Edita o rótulo (resposta esperada) de um item no gabarito.
 * `suggestion` é o resultado atual do pipeline, que pode ser aceito com um clique.
 */
export function LabelEditor(props: {
  itemId: string;
  itemName: string;
  unit: string | null;
  suggestion?: Suggestion;
  onChange?: (label: GoldenLabel | null) => void;
}) {
  const { golden, reloadGolden, catalogNames } = usePanel();
  const current = golden[props.itemId] ?? null;
  const listId = useId();

  const initialOutcome = (): Outcome | "" =>
    current ? ((current.expected_candidate_type ?? "NOT_FOUND") as Outcome) : "";
  const [outcome, setOutcome] = useState<Outcome | "">(initialOutcome);
  const [candidate, setCandidate] = useState(current?.expected_candidate ?? "");
  const [notes, setNotes] = useState(current?.notes ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    setOutcome(initialOutcome());
    setCandidate(current?.expected_candidate ?? "");
    setNotes(current?.notes ?? "");
    setSaved(false);
    setError(null);
  }, [props.itemId, current?.updated_at]);

  const isFound = outcome !== "" && outcome !== "NOT_FOUND";
  const options = isFound ? catalogNames[outcome as CandidateType] ?? [] : [];

  async function save(next?: { outcome: Outcome; candidate: string | null }) {
    const o = next?.outcome ?? outcome;
    if (!o || o === "ERROR") return;
    const found = o !== "NOT_FOUND";
    const label: LabelInput = {
      item_name: props.itemName,
      unit: props.unit,
      expected_status: found ? "FOUND" : "NOT_FOUND",
      expected_candidate_type: found ? (o as CandidateType) : null,
      expected_candidate: found ? (next ? next.candidate : candidate.trim() || null) : null,
      notes: notes.trim() || null,
    };
    setBusy(true);
    setError(null);
    try {
      const stored = await api.saveLabel(props.itemId, label);
      await reloadGolden();
      setSaved(true);
      props.onChange?.(stored);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (!confirm(`Remover ${props.itemId} do gabarito?`)) return;
    setBusy(true);
    try {
      await api.deleteLabel(props.itemId);
      await reloadGolden();
      props.onChange?.(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const suggestion = props.suggestion;
  const canAccept = suggestion && suggestion.outcome !== "ERROR";

  return (
    <div className="stack">
      <div className="row">
        <h3>Gabarito</h3>
        <span className="spacer" />
        {current ? (
          <span className="small muted">atualizado {dateTime(current.updated_at)}</span>
        ) : (
          <span className="pill">sem classe real</span>
        )}
      </div>

      {canAccept && (
        <button
          className="btn btn-sm"
          disabled={busy}
          onClick={() => {
            setOutcome(suggestion.outcome);
            setCandidate(suggestion.candidate ?? "");
            void save({ outcome: suggestion.outcome, candidate: suggestion.candidate });
          }}
          title="Grava a classe predita e o candidato como classe real"
        >
          ✓ Aceitar resultado atual como gabarito
        </button>
      )}

      <label className="field">
        Classe real
        <select
          className="input"
          value={outcome}
          onChange={(e) => {
            setOutcome(e.target.value as Outcome);
            setSaved(false);
          }}
        >
          <option value="" disabled>
            Selecione…
          </option>
          {EXPECTED.map((o) => (
            <option key={o} value={o}>
              {o === "NOT_FOUND" ? "Não encontrado — sem equivalente" : `Encontrado — ${OUTCOMES[o].label}`}
            </option>
          ))}
        </select>
      </label>

      {isFound && (
        <label className="field">
          Candidato real <span className="muted">(opcional: vazio confere só status e tipo)</span>
          <input
            className="input"
            list={listId}
            value={candidate}
            placeholder="nome técnico do catálogo"
            onChange={(e) => {
              setCandidate(e.target.value);
              setSaved(false);
            }}
          />
          <datalist id={listId}>
            {options.map((name) => (
              <option key={name} value={name} />
            ))}
          </datalist>
        </label>
      )}

      <label className="field">
        Observação
        <input
          className="input"
          value={notes}
          placeholder="por que esta é a classe correta"
          onChange={(e) => {
            setNotes(e.target.value);
            setSaved(false);
          }}
        />
      </label>

      {error && <Notice kind="error">{error}</Notice>}

      <div className="row">
        <button className="btn btn-primary" disabled={busy || !outcome} onClick={() => void save()}>
          {busy ? <Spinner /> : null} Salvar no gabarito
        </button>
        {current && (
          <button className="btn btn-danger" disabled={busy} onClick={() => void remove()}>
            Remover
          </button>
        )}
        {saved && !busy && <span className="small" style={{ color: "var(--good-ink)" }}>✓ salvo</span>}
      </div>
    </div>
  );
}
