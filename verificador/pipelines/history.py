"""Histórico de execuções do pipeline.

Cada execução gravada (pelo `main.py --run` ou pelo painel) vira uma pasta em
`<output_dir>/runs/<data>_<run_id>/` com:

- `inferences.csv` e `inferences.parquet`: as linhas do resultado;
- `run.json`: os metadados (`RunManifest`): quando, de onde, com quais modelos,
  limiares e ordem da cascata.

O `inferences.csv` da raiz de `output_dir` continua sendo a cópia da última execução,
para quem lê o arquivo direto. Abrir o painel só lê o histórico: não chama o modelo.
"""

from __future__ import annotations

import io
import json
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from verificador.config import PROJECT_ROOT, AppSettings
from verificador.config.settings import PathSettings
from verificador.models.schemas import CandidateType, InferenceRecord, MatchStatus

RUNS_DIR_NAME = "runs"
MANIFEST_NAME = "run.json"
NUMERIC_COLUMNS: tuple[str, ...] = ("score", "latency_ms", "input_tokens", "output_tokens")
UPLOAD_SOURCE = "arquivo"
"""Origem das execuções enviadas por arquivo (feitas fora do painel e do `main.py`)."""
UPLOAD_REQUIRED_COLUMNS: tuple[str, ...] = ("item_id", "status")
"""Colunas mínimas de um arquivo de resultados enviado; as demais são opcionais."""
UPLOAD_DEFAULTS: dict[str, object] = {
    "latency_ms": 0.0,
    "input_tokens": 0,
    "output_tokens": 0,
    "executed_agents": "",
    "latency_by_agent_ms": "{}",
    "trace_by_agent": "{}",
    "pipeline_version": "",
}
"""Valor das colunas opcionais quando o arquivo não as traz."""
UPLOAD_FORMATS: tuple[str, ...] = (".xlsx", ".csv", ".json")
"""Extensões aceitas no envio de uma execução feita fora do painel."""
UPLOAD_TEMPLATE_ROWS: tuple[dict[str, object], ...] = (
    {
        "item_id": "ORC-001",
        "item_name": 'Rack 19" 44U para sala online',
        "status": "FOUND",
        "candidate_type": "MATERIAL_BANCO",
        "candidate": 'Rack padrão 19" 44U',
        "score": 0.95,
    },
    {
        "item_id": "ORC-011",
        "item_name": "Taxa de mobilização especial",
        "status": "NOT_FOUND",
        "candidate_type": None,
        "candidate": None,
        "score": None,
    },
)
"""Linhas de exemplo do modelo de planilha oferecido para download."""


class ResultsFileError(ValueError):
    """Arquivo de resultados enviado fora do formato esperado (mensagem para o usuário)."""


class RunManifest(BaseModel):
    """Metadados de uma execução gravada no histórico."""

    model_config = ConfigDict(frozen=True)

    run_id: str = Field(min_length=1)
    executed_at: datetime
    source: str = Field(description='quem executou: "main.py", "painel" ou "importado"')
    dataset: str = Field(description="CSV de entrada (caminho relativo à raiz do projeto)")
    pipeline_version: str = ""
    agent_order: tuple[str, ...] = ()
    thresholds: dict[str, float] = Field(default_factory=dict)
    models: dict[str, str] = Field(default_factory=dict, description="modelo de cada agente")
    items: int = Field(default=0, ge=0)
    folder: str = Field(default="", description="pasta da execução dentro de runs/")


def read_results_csv(path: Path) -> pd.DataFrame:
    """Lê um CSV de resultados com vazios como None e as colunas numéricas convertidas.

    Args:
        path: Arquivo `inferences.csv`.

    Returns:
        DataFrame pronto para métricas e avaliação.
    """
    return _normalize(pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8"))


def parse_results_file(data: bytes, filename: str) -> pd.DataFrame:
    """Lê um arquivo de resultados enviado pelo usuário: planilha Excel, CSV ou JSON.

    O formato vem da extensão do nome do arquivo. O JSON é uma lista de objetos (um por
    item, com as colunas como campos) ou um objeto com essa lista em `items`.

    Args:
        data: Conteúdo do arquivo.
        filename: Nome do arquivo (define o formato).

    Returns:
        DataFrame com vazios como None e colunas numéricas convertidas.

    Raises:
        ResultsFileError: Se o formato não for aceito ou o arquivo não puder ser lido.
    """
    suffix = Path(filename).suffix.lower()
    if suffix not in UPLOAD_FORMATS:
        accepted = ", ".join(UPLOAD_FORMATS)
        raise ResultsFileError(f"formato {suffix or 'sem extensão'} não aceito; use {accepted}")
    if not data.strip():
        raise ResultsFileError("o arquivo está vazio")
    if suffix == ".csv":
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252")  # CSV salvo pelo Excel no Windows
        return parse_results_text(text)
    if suffix == ".json":
        return _clean_upload(_read_json_rows(data))
    try:
        df = pd.read_excel(io.BytesIO(data), sheet_name=0, dtype=object, engine="openpyxl")
    except Exception as exc:  # o openpyxl levanta vários tipos para arquivos corrompidos
        raise ResultsFileError(f"não foi possível ler a planilha: {exc}") from exc
    return _clean_upload(df)


def _read_json_rows(data: bytes) -> pd.DataFrame:
    """Linhas de um JSON de resultados: lista de objetos ou `{"items": [...]}`.

    Args:
        data: Conteúdo do arquivo.

    Returns:
        Uma linha por objeto.

    Raises:
        ResultsFileError: Se o JSON for inválido ou não tiver a lista de itens.
    """
    try:
        payload = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ResultsFileError(f"não foi possível ler o JSON: {exc}") from exc
    rows = payload.get("items") if isinstance(payload, dict) else payload
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ResultsFileError(
            'o JSON deve ser uma lista de objetos, um por item (ou {"items": [...]})'
        )
    return pd.DataFrame(rows)


def _clean_upload(df: pd.DataFrame) -> pd.DataFrame:
    """Planilha ou JSON lidos com tipos variados: tudo vira texto e depois é normalizado.

    Args:
        df: Linhas lidas do arquivo.

    Returns:
        DataFrame no mesmo formato de `parse_results_text`.
    """

    def as_text(value: object) -> str:
        if value is None or (isinstance(value, float) and pd.isna(value)):
            return ""
        if isinstance(value, float) and value.is_integer():
            return str(int(value))  # 120.0 de uma célula numérica vira "120"
        if isinstance(value, datetime):
            return value.isoformat()
        return str(value)

    df.columns = [str(c) for c in df.columns]
    return _tidy(df.dropna(how="all").map(as_text))


def results_template_xlsx(catalog_names: Mapping[str, str] | None = None) -> bytes:
    """Modelo de planilha para enviar uma execução feita fora do painel.

    Args:
        catalog_names: Código do catálogo -> nome no painel; sem ele, o exemplo usa o código.

    Returns:
        Arquivo `.xlsx` com as colunas principais e duas linhas de exemplo.
    """
    buffer = io.BytesIO()
    example = pd.DataFrame(list(UPLOAD_TEMPLATE_ROWS))
    example["candidate_type"] = [
        (catalog_names or {}).get(code, code) for code in example["candidate_type"]
    ]
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        example.to_excel(writer, sheet_name="execucao", index=False)
        sheet = writer.sheets["execucao"]
        for column, width in zip("ABCDEF", (12, 34, 13, 18, 26, 8), strict=True):
            sheet.column_dimensions[column].width = width
        sheet.freeze_panes = "A2"
    return buffer.getvalue()


def parse_results_text(text: str) -> pd.DataFrame:
    """Lê o texto de um CSV de resultados enviado pelo usuário.

    Aceita vírgula ou ponto e vírgula como separador e ignora o BOM do Excel.

    Args:
        text: Conteúdo do arquivo.

    Returns:
        DataFrame com vazios como None e colunas numéricas convertidas.

    Raises:
        ResultsFileError: Se o texto estiver vazio ou não for um CSV legível.
    """
    text = text.lstrip("\ufeff")
    if not text.strip():
        raise ResultsFileError("o arquivo está vazio")
    try:
        df = pd.read_csv(
            io.StringIO(text), dtype=str, keep_default_na=False, sep=None, engine="python"
        )
    except (pd.errors.ParserError, pd.errors.EmptyDataError, ValueError) as exc:
        raise ResultsFileError(f"não foi possível ler o CSV: {exc}") from exc
    return _tidy(df)


def _tidy(df: pd.DataFrame) -> pd.DataFrame:
    """Limpa as linhas de um arquivo enviado, lidas como texto.

    Nomes de coluna em minúsculas, espaços nas pontas removidos e vírgula decimal
    convertida nas colunas numéricas.

    Args:
        df: Linhas do arquivo, todas as células como texto.

    Returns:
        O DataFrame normalizado (`_normalize`).
    """
    df.columns = [str(c).strip().lower() for c in df.columns]
    df = df.apply(lambda col: col.str.strip())
    # Planilhas em português gravam "0,9": vírgula decimal vira ponto nas colunas numéricas.
    for column in NUMERIC_COLUMNS:
        if column in df:
            df[column] = df[column].str.replace(",", ".", regex=False)
    return _normalize(df)


def _normalize(df: pd.DataFrame) -> pd.DataFrame:
    """Vazios viram None e as colunas numéricas viram números.

    Args:
        df: Resultado lido como texto.

    Returns:
        O DataFrame normalizado.
    """
    df = df.replace({"": None})
    for column in NUMERIC_COLUMNS:
        if column in df:
            df[column] = pd.to_numeric(df[column], errors="coerce")
    return df


def _relative(path: Path, root: Path) -> str:
    """Caminho relativo à raiz do projeto, quando possível.

    Args:
        path: Caminho absoluto.
        root: Raiz do projeto.

    Returns:
        Caminho relativo com barras normais, ou o absoluto se estiver fora da raiz.
    """
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path)


class RunHistory:
    """Grava e lê as execuções em `<output_dir>/runs`."""

    def __init__(self, paths: PathSettings, project_root: Path | None = None) -> None:
        """Guarda os caminhos de saída.

        Args:
            paths: Caminhos configurados (usa `output_dir` e o `inferences.csv` da raiz).
            project_root: Raiz para exibir caminhos relativos (padrão: a do projeto).
        """
        self._paths = paths
        self._root = project_root or PROJECT_ROOT
        self.runs_dir = paths.output_dir / RUNS_DIR_NAME

    # -- Gravação ----------------------------------------------------------------------

    def save(
        self,
        df_results: pd.DataFrame,
        settings: AppSettings,
        *,
        source: str,
        dataset: Path | str | None = None,
    ) -> RunManifest:
        """Grava uma execução no histórico e atualiza a cópia da última execução.

        Args:
            df_results: Resultado do pipeline (uma linha por item).
            settings: Configuração usada na execução (ordem, limiares, modelos).
            source: Quem executou ("main.py" ou "painel").
            dataset: CSV de entrada; None usa o configurado.

        Returns:
            Metadados da execução gravada.

        Raises:
            ValueError: Se o resultado estiver vazio (não há o que gravar).
        """
        if df_results.empty:
            raise ValueError("resultado vazio: nada para gravar no histórico")
        first = df_results.iloc[0]
        run_id = str(first.get("run_id") or "")
        executed_at = _parse_datetime(first.get("executed_at"))
        dataset_path = dataset if dataset is not None else settings.paths.input_csv
        manifest = RunManifest(
            run_id=run_id,
            executed_at=executed_at,
            source=source,
            dataset=_relative(dataset_path, self._root)
            if isinstance(dataset_path, Path)
            else dataset_path,
            pipeline_version=str(first.get("pipeline_version") or settings.pipeline.version),
            agent_order=tuple(settings.orchestrator.agent_order),
            thresholds={name: a.threshold for name, a in settings.agents.items()},
            models={name: settings.model_for(name) for name in settings.orchestrator.agent_order},
            items=len(df_results),
            folder=f"{executed_at:%Y%m%d-%H%M%S}_{run_id[:8]}",
        )
        self._write(df_results, manifest)
        # Cópia da última execução na raiz de output_dir (quem lê o CSV direto).
        self._paths.output_dir.mkdir(parents=True, exist_ok=True)
        df_results.to_csv(self._paths.output_csv, index=False, encoding="utf-8")
        df_results.to_parquet(self._paths.output_parquet, index=False, engine="pyarrow")
        logger.success(
            "Execução {run} gravada no histórico: {folder}",
            run=run_id[:8],
            folder=str(self.runs_dir / manifest.folder),
            run_id=run_id,
            event="run_saved",
        )
        return manifest

    def _write(self, df_results: pd.DataFrame, manifest: RunManifest) -> None:
        """Escreve a pasta da execução (resultado e `run.json`).

        Args:
            df_results: Linhas do resultado.
            manifest: Metadados da execução.
        """
        folder = self.runs_dir / manifest.folder
        folder.mkdir(parents=True, exist_ok=True)
        df_results.to_csv(folder / "inferences.csv", index=False, encoding="utf-8")
        df_results.to_parquet(folder / "inferences.parquet", index=False, engine="pyarrow")
        (folder / MANIFEST_NAME).write_text(manifest.model_dump_json(indent=2), encoding="utf-8")

    def import_legacy(self) -> RunManifest | None:
        """Leva para o histórico o `inferences.csv` gravado antes de o histórico existir.

        Só age quando o histórico está vazio e o CSV da raiz tem o formato atual.

        Returns:
            Metadados da execução importada, ou None se não havia o que importar.
        """
        legacy = self._paths.output_csv
        if self.list() or not legacy.exists():
            return None
        df = read_results_csv(legacy)
        if df.empty or "item_id" not in df.columns or "run_id" not in df.columns:
            return None
        if not df.iloc[0].get("run_id"):
            df["run_id"] = "importado"
        manifest = self._external_manifest(
            df, source="importado", dataset=_relative(self._paths.input_csv, self._root)
        )
        self._write(df, manifest)
        return manifest

    def import_results(
        self,
        df: pd.DataFrame,
        *,
        filename: str,
        catalog_names: Mapping[str, str] | None = None,
    ) -> RunManifest:
        """Leva para o histórico uma execução feita fora do painel e do `main.py`.

        Só `item_id` e `status` são obrigatórios; as colunas que faltarem recebem um
        valor neutro (tempo e tokens zerados, sem rastro). Sem `run_id`, a execução
        ganha um identificador novo; sem `executed_at`, vale o momento do envio. A
        cópia da última execução na raiz de `output_dir` não muda.

        Args:
            df: Linhas do arquivo (`parse_results_text`).
            filename: Nome do arquivo enviado (vira o "dataset" da execução).
            catalog_names: Código do catálogo -> nome no painel, aceito como sinônimo do
                código em `candidate_type`.

        Returns:
            Metadados da execução gravada.

        Raises:
            ResultsFileError: Se o arquivo não tiver o formato esperado ou a execução já
                estiver no histórico.
        """
        df = _validate_upload(df.copy(), catalog_names or {})
        run_ids = {str(v) for v in df["run_id"].dropna().unique()} if "run_id" in df else set()
        if len(run_ids) > 1:
            raise ResultsFileError(
                f"o arquivo tem {len(run_ids)} execuções (run_id diferentes); envie uma por vez"
            )
        run_id = run_ids.pop() if run_ids else uuid.uuid4().hex
        if any(m.run_id == run_id for m in self.list()):
            raise ResultsFileError(f"a execução {run_id[:8]} já está no histórico")
        now = datetime.now(UTC).isoformat()
        df["run_id"] = run_id
        df["executed_at"] = df["executed_at"].fillna(now) if "executed_at" in df else now
        for column in InferenceRecord.column_names():
            if column not in df:
                df[column] = UPLOAD_DEFAULTS.get(column)
            elif column in UPLOAD_DEFAULTS:
                df[column] = df[column].fillna(UPLOAD_DEFAULTS[column])
        df["item_name"] = df["item_name"].fillna("")
        columns = InferenceRecord.column_names()
        df = df[columns + [c for c in df.columns if c not in columns]]
        manifest = self._external_manifest(df, source=UPLOAD_SOURCE, dataset=filename)
        self._write(df, manifest)
        logger.success(
            "Execução {run} importada de {file}: {items} itens",
            run=run_id[:8],
            file=filename,
            items=len(df),
            run_id=run_id,
            event="run_imported",
        )
        return manifest

    def _external_manifest(self, df: pd.DataFrame, *, source: str, dataset: str) -> RunManifest:
        """Metadados de uma execução vinda de fora (sem a configuração que a gerou).

        Args:
            df: Linhas da execução, com `run_id` preenchido.
            source: Origem ("importado" ou "arquivo").
            dataset: Arquivo de entrada ou enviado.

        Returns:
            Metadados com o modelo lido do rastro das linhas, quando houver.
        """
        first = df.iloc[0]
        executed_at = _parse_datetime(first.get("executed_at"))
        run_id = str(first.get("run_id"))
        return RunManifest(
            run_id=run_id,
            executed_at=executed_at,
            source=source,
            dataset=dataset,
            pipeline_version=str(first.get("pipeline_version") or ""),
            models=_models_from_traces(df),
            items=len(df),
            folder=f"{executed_at:%Y%m%d-%H%M%S}_{run_id[:8]}",
        )

    # -- Leitura -----------------------------------------------------------------------

    def list(self) -> list[RunManifest]:
        """Execuções do histórico, da mais recente para a mais antiga.

        Returns:
            Metadados de cada execução válida (pastas sem `run.json` legível são ignoradas).
        """
        if not self.runs_dir.exists():
            return []
        manifests = []
        for path in self.runs_dir.glob(f"*/{MANIFEST_NAME}"):
            try:
                manifests.append(
                    RunManifest.model_validate_json(path.read_text(encoding="utf-8")).model_copy(
                        update={"folder": path.parent.name}
                    )
                )
            except (OSError, ValidationError, json.JSONDecodeError):
                logger.warning(
                    "run.json ilegível ignorado: {path}", path=str(path), event="run_skipped"
                )
        return sorted(manifests, key=lambda m: m.executed_at, reverse=True)

    def get(self, run_id: str) -> RunManifest | None:
        """Metadados de uma execução.

        Args:
            run_id: Identificador da execução (completo ou o prefixo da pasta).

        Returns:
            Metadados, ou None se a execução não existir.
        """
        return next(
            (m for m in self.list() if m.run_id == run_id or m.run_id.startswith(run_id)), None
        )

    def latest(self) -> RunManifest | None:
        """Execução mais recente, ou None com o histórico vazio."""
        runs = self.list()
        return runs[0] if runs else None

    def load(self, manifest: RunManifest) -> pd.DataFrame:
        """Linhas de uma execução do histórico.

        Args:
            manifest: Execução a ler.

        Returns:
            DataFrame com as colunas numéricas convertidas.
        """
        return read_results_csv(self.runs_dir / manifest.folder / "inferences.csv")


def _validate_upload(df: pd.DataFrame, catalog_names: Mapping[str, str]) -> pd.DataFrame:
    """Confere as colunas e os valores mínimos de um arquivo de resultados enviado.

    Args:
        df: Linhas do arquivo.
        catalog_names: Código do catálogo -> nome no painel.

    Returns:
        O DataFrame com `status` em maiúsculas e `candidate_type` como código.

    Raises:
        ResultsFileError: Com a lista do que está errado, para o usuário corrigir.
    """
    if df.empty:
        raise ResultsFileError("o arquivo não tem linhas")
    missing = [c for c in UPLOAD_REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise ResultsFileError(
            f"faltam as colunas obrigatórias {', '.join(missing)} "
            f"(colunas encontradas: {', '.join(map(str, df.columns))})"
        )
    problems: list[str] = []
    if df["item_id"].isna().any():
        problems.append(f"{int(df['item_id'].isna().sum())} linha(s) sem item_id")
    duplicated = sorted(df.loc[df["item_id"].duplicated(), "item_id"].dropna().astype(str))
    if duplicated:
        problems.append(f"item_id repetido: {', '.join(duplicated[:5])}")
    df["status"] = df["status"].str.upper()
    statuses = {s.value for s in MatchStatus}
    bad_status = sorted({str(v) for v in df["status"] if v not in statuses})
    if bad_status:
        problems.append(
            f"status inválido: {', '.join(bad_status[:5])} (use {', '.join(sorted(statuses))})"
        )
    types = {t.value for t in CandidateType}
    codes = {name.upper(): code for code, name in catalog_names.items()}
    df["candidate_type"] = (
        df["candidate_type"].str.strip().str.upper().replace(codes)
        if "candidate_type" in df
        else None
    )
    found = df["status"] == MatchStatus.FOUND.value
    bad_type = df.loc[found & ~df["candidate_type"].isin(types), "item_id"].astype(str)
    if not bad_type.empty:
        problems.append(
            "itens FOUND sem candidate_type válido "
            f"({', '.join(catalog_names.get(t, t) for t in sorted(types))}): "
            f"{', '.join(bad_type[:5])}"
        )
    if problems:
        raise ResultsFileError("; ".join(problems))
    df["item_id"] = df["item_id"].astype(str)
    return df


def _parse_datetime(value: object) -> datetime:
    """Data da execução gravada nas linhas (ou agora, se ausente/ilegível).

    Args:
        value: Valor da coluna `executed_at`.

    Returns:
        Data com fuso horário.
    """
    try:
        parsed = pd.Timestamp(str(value)).to_pydatetime()
    except (ValueError, TypeError):
        return datetime.now(UTC)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _models_from_traces(df: pd.DataFrame) -> dict[str, str]:
    """Modelo de cada agente lido do rastro gravado nas linhas (execuções importadas).

    Args:
        df: Resultado com a coluna `trace_by_agent` (JSON por linha).

    Returns:
        Agente -> "provedor:modelo" (vazio se o rastro não tiver modelo).
    """
    models: dict[str, str] = {}
    for raw in df.get("trace_by_agent", pd.Series(dtype=str)).dropna():
        try:
            traces = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            continue
        for agent, trace in traces.items():
            if isinstance(trace, dict) and trace.get("model"):
                models.setdefault(agent, trace["model"])
    return models
