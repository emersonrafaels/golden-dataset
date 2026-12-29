"""Passo 7: teste contra a base.

Compara um sistema com a versão congelada e decide: aprovar, bloquear ou coletar mais
casos, com a regra do tipo de caso. O sistema recebe só `id`, `text` e `context`, nunca a
referência.

    python step7_test.py --dir meu_golden --system system_example.py
    python step7_test.py --dir meu_golden --predictions respostas.csv
    python step7_test.py --dir meu_golden --system meu.py --judge meu_juiz.py
    python step7_test.py --dir meu_golden --system meu.py --compare anterior.json

`--system` aponta um arquivo Python com `predict(case)`. Ele devolve a classe, a resposta,
`(classe, resposta)` ou um dict com `label`, `answer` e `sources`. `--predictions` aponta um
CSV com `id`, `label`, `answer`, `sources` e `verdict` (só `id` e a resposta são
obrigatórios); as entradas para gerá-lo estão em `versions/v<N>/inputs_holdout.csv`.

`--judge` aponta um arquivo com `judge(case, reference, output)`, que devolve True, False ou
`(bool, motivo)`: útil quando a comparação de textos não basta. Valide o juiz contra
pessoas antes de confiar nele.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from genai_eval import (
    ERROR,
    KINDS,
    SUITES,
    Output,
    evaluate,
    normalize,
    percent,
    to_output,
)
from golden_io import (
    SPLITS,
    LabError,
    Task,
    make_parser,
    read_csv,
    run,
    write_json,
)
from step6_freeze import content_hash

DECISIONS = {"APPROVED": "✓ APROVAR", "BLOCKED": "✕ BLOQUEAR", "COLLECT_MORE": "… COLETAR MAIS"}
_YES, _NO = {"sim", "s", "ok", "1", "true"}, {"nao", "n", "0", "false"}


# -- Versão e sistema ----------------------------------------------------------------------


def load_version(folder: Path, name: str | None) -> tuple[Path, dict[str, Any]]:
    """Lê uma versão (padrão: a mais recente) e confere o hash.

    Raises:
        LabError: Se não houver versão ou se ela mudou depois de congelada.
    """
    root = folder / "versions"
    found = [
        p
        for p in root.glob("v*")
        if re.fullmatch(r"v\d+", p.name) and (p / "golden_set.json").exists()
    ]
    if name:
        found = [p for p in found if p.name == name]
    if not found:
        raise LabError(f"nenhuma versão congelada em {root}; rode o step6_freeze.py")
    path = max(found, key=lambda p: int(p.name[1:]))
    content = json.loads((path / "golden_set.json").read_text(encoding="utf-8"))
    if content_hash(content) != content["sha256"]:
        raise LabError(f"{path} mudou depois de congelada (o hash não confere); gere outra versão")
    return path, content


def load_function(path: Path, folder: Path, function: str) -> Callable[..., Any]:
    """Importa um arquivo Python e devolve a função pedida (`predict` ou `judge`).

    Se o arquivo tiver `setup(folder)`, ela roda uma vez antes do primeiro caso.

    Raises:
        LabError: Se o arquivo não existir ou não tiver a função.
    """
    if not path.exists() and (Path(__file__).parent / path).exists():
        path = Path(__file__).parent / path
    name = f"golden_lab_{function}_{path.stem}"
    spec = importlib.util.spec_from_file_location(name, path) if path.exists() else None
    if spec is None or spec.loader is None:
        raise LabError(f"arquivo não encontrado: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses do arquivo procuram o próprio módulo aqui
    sys.path.insert(0, str(path.parent.resolve()))
    spec.loader.exec_module(module)
    if not callable(getattr(module, function, None)):
        raise LabError(f"{path} precisa ter uma função {function}")
    if callable(getattr(module, "setup", None)):
        module.setup(folder)
    return getattr(module, function)


def run_system(
    predict: Callable[[dict[str, str]], Any], task: Task, cases: Sequence[dict[str, Any]]
) -> dict[str, Output]:
    """Chama o sistema para cada caso, sem entregar a referência."""
    outputs = {}
    for case in cases:
        try:
            raw = predict({key: case[key] for key in ("id", "text", "context")})
        # Captura ampla de propósito: uma falha do sistema vira erro técnico do caso.
        except Exception as exc:
            print(f"  ! {case['id']}: {type(exc).__name__}: {exc}")
            outputs[case["id"]] = Output(ERROR, detail=f"{type(exc).__name__}: {exc}")
            continue
        outputs[case["id"]] = check_output(task, case["id"], raw)
    return outputs


def read_predictions(path: Path, task: Task, cases: Sequence[dict[str, Any]]) -> dict[str, Output]:
    """Lê as respostas de um CSV; precisa haver exatamente uma por caso.

    Raises:
        LabError: Se faltar, sobrar ou repetir algum caso, ou se houver valor inválido.
    """
    rows = read_csv(path)
    ids, expected = [row.get("id", "") for row in rows], {c["id"] for c in cases}
    if len(ids) != len(set(ids)) or set(ids) != expected:
        missing, extra = sorted(expected - set(ids)), sorted(set(ids) - expected)
        raise LabError(
            f"{path} precisa de uma linha por caso do conjunto testado. "
            f"Faltam: {missing or 'nenhum'}. Sobram: {extra or 'nenhum'}."
        )
    outputs = {}
    for row in rows:
        verdict = normalize(row.get("verdict", ""))
        if verdict and verdict not in _YES | _NO:
            raise LabError(f"{row['id']}: verdict precisa ser sim, não ou vazio")
        raw = {key: row.get(key, "") for key in ("label", "answer", "sources")}
        raw["verdict"] = verdict in _YES if verdict else None
        outputs[row["id"]] = check_output(task, row["id"], raw)
    return outputs


def check_output(task: Task, case_id: str, raw: Any) -> Output:
    """Resposta do sistema no formato da avaliação.

    Raises:
        LabError: Se a classe faltar ou não estiver no `task.json`.
    """
    try:
        return to_output(task, raw)
    except ValueError as exc:
        raise LabError(f"{case_id}: {exc} (task.json)") from exc


def run_judge(
    judge: Callable[[dict[str, str], dict[str, str], dict[str, str]], Any],
    task: Task,
    cases: Sequence[dict[str, Any]],
    outputs: dict[str, Output],
) -> None:
    """Pede o parecer do juiz sobre o conteúdo das respostas com a classe certa.

    O juiz vê a referência; o sistema testado, nunca. Um juiz que falha não vira erro do
    sistema: o caso fica com a conferência automática.
    """
    for case in cases:
        output, reference = outputs[case["id"]], case["reference"]
        if output.verdict is not None or output.label != reference["label"]:
            continue
        if not task.takes_answer(output.label):
            continue
        visible = {key: case[key] for key in ("id", "text", "context")}
        answer = {"answer": output.answer, "sources": output.sources}
        try:
            opinion = judge(visible, reference, answer)
        except Exception as exc:
            print(f"  ! juiz, {case['id']}: {type(exc).__name__}: {exc}")
            continue
        verdict, reason = opinion if isinstance(opinion, tuple) else (opinion, "")
        if not isinstance(verdict, bool):
            raise LabError(f"{case['id']}: o juiz precisa devolver True ou False")
        outputs[case["id"]] = replace(output, verdict=verdict, detail=str(reason))


def print_report(task: Task, report: dict[str, Any]) -> None:
    """Resumo do teste no terminal."""
    kind = KINDS[task.kind]
    for key, name in SUITES.items():
        suite = report["suites"][key]
        if not suite["n"]:
            print(f"{name}: sem casos pontuáveis")
            continue
        print(
            f"{name}: {suite['passed']} de {suite['n']} ({percent(suite['accuracy'])}, "
            f"intervalo de {percent(suite['low'])} a {percent(suite['high'])})"
        )
        for metric, value in suite["metrics"].items():
            title = kind.metrics[metric].replace("@k", f"@{task.top_k}")
            print(f"    {title}: {value:.2f}")
        if suite["table"]:
            print(f"    {kind.table_name:<22} casos  precisão  recall   F1")
        for row in suite["table"]:
            cells = (
                "   —" if row[name] is None else f"{row[name]:.2f}"
                for name in ("precision", "recall", "f1")
            )
            print(
                "    {:<22} {:>5}  {:>8}  {:>6} {:>4}".format(
                    row["name"][:22], row["support"], *cells
                )
            )
    print(f"Erros impeditivos: {report['critical_errors']} ({kind.critical_rule})")
    if report["abstained_total"]:
        accepted, total = report["abstained_accepted"], report["abstained_total"]
        print(f"Respondeu em casos de abstenção: {accepted} de {total} (fora da nota)")
    if failures := [i for i in report["items"] if i["ok"] is False]:
        print("\nNão conferem:")
        for item in failures:
            print(f"  {'‼' if item['critical'] else '✕'} {item['id']} {_short(item['text'])}")
            if kind.context_required:
                print(f"      {kind.context_name.lower()}: {_short(item['context'])}")
            print(f"      esperado: {_side(item['expected'])}")
            print(f"      obtido:   {_side(item['predicted'])}")
            print(f"      motivo:   {'; '.join(item['notes'])}")


def _side(side: dict[str, str]) -> str:
    """Classe e resposta em uma linha."""
    return _short(f"{side['label']}: {side['answer']}" if side["answer"] else side["label"])


def _short(text: str, size: int = 160) -> str:
    """Texto em uma linha, cortado para caber no terminal."""
    line = " ".join(text.split())
    return line if len(line) <= size else f"{line[: size - 1]}…"


def print_comparison(report: dict[str, Any], path: Path) -> None:
    """Comparação pareada com um teste anterior da mesma versão e do mesmo conjunto.

    Raises:
        LabError: Se o relatório anterior for de outra base.
    """
    if not path.exists():
        raise LabError(f"relatório não encontrado: {path}")
    other = json.loads(path.read_text(encoding="utf-8"))
    if any(other.get(key) != report[key] for key in ("sha256", "split")):
        raise LabError(f"{path} é de outra versão ou de outro conjunto: não dá para comparar")
    before = {i["id"]: i["ok"] for i in other["items"]}
    print(f"\nComparado com {other['system']}:")
    for title, now in (("Passou a acertar", True), ("Passou a errar", False)):
        changed = [
            i["id"] for i in report["items"] if i["ok"] is now and before[i["id"]] is not now
        ]
        print(f"  {title}: {', '.join(changed) or 'nenhum'}")


def main(argv: Sequence[str] | None = None) -> int:
    """Testa o sistema e grava o relatório na pasta da versão.

    Returns:
        0 se aprovado (ou em desenvolvimento, que não decide), 1 nos demais casos. Serve
        de gate num pipeline de CI.
    """
    parser = make_parser(__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--system", type=Path, help="arquivo .py com predict(case)")
    source.add_argument("--predictions", type=Path, help="CSV com as respostas do sistema")
    parser.add_argument("--judge", type=Path, help="arquivo .py com judge(case, reference, output)")
    parser.add_argument("--version", help="versão a usar (padrão: a mais recente)")
    parser.add_argument("--split", choices=("holdout", "dev"), default="holdout")
    parser.add_argument("--compare", type=Path, help="relatório de um teste anterior")
    args = parser.parse_args(argv)

    folder, content = load_version(args.dir, args.version)
    task = Task(**content["task"])
    cases = [c for c in content["cases"] if c["split"] == args.split]
    if not cases:
        raise LabError(f"a versão {folder.name} não tem casos em {SPLITS[args.split]}")
    if args.system:
        outputs = run_system(load_function(args.system, args.dir, "predict"), task, cases)
    else:
        outputs = read_predictions(args.predictions, task, cases)
    if args.judge:
        run_judge(load_function(args.judge, args.dir, "judge"), task, cases, outputs)

    now = datetime.now(UTC)
    report = {
        "version": folder.name,
        "sha256": content["sha256"],
        "split": args.split,
        "system": (args.system or args.predictions).name,
        "judge": args.judge.name if args.judge else None,
        "executed_at": now.isoformat(timespec="seconds"),
        **evaluate(task, cases, outputs),
    }
    if args.split != "holdout":
        report["decision"] = None
    print(f"{report['system']} × {folder.name} ({SPLITS[args.split]}, {len(cases)} casos)\n")
    print_report(task, report)
    if args.compare:
        print_comparison(report, args.compare)
    path = folder / "tests" / f"{now:%Y%m%d-%H%M%S-%f}.json"
    write_json(path, report)

    if report["decision"]:
        print(f"\n{DECISIONS[report['decision']]}")
    else:
        print("\nDesenvolvimento orienta ajustes; quem decide é o holdout.")
    for reason in report["reasons"]:
        print(f"  {reason}")
    if report["cases_needed"]:
        print(f"  Mantido o acerto, cerca de {report['cases_needed']} casos no núcleo bastariam.")
    print(f"\nRelatório: {path}")
    return 0 if report["decision"] in (None, "APPROVED") else 1


if __name__ == "__main__":
    run(main)
