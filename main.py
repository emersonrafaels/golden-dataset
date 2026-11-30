"""Ponto de entrada: abre o painel e, com --run, executa um novo teste do pipeline.

Uso:
    python main.py                  # abre o painel com a última execução (não chama o modelo)
    python main.py --run            # executa o pipeline (novo teste), grava e abre o painel
    python main.py --run --no-panel # só executa e grava
    python main.py --port 8080      # painel em outra porta

Os parâmetros da execução ficam nas variáveis logo abaixo dos imports. Com valor
None, vale o que está em `config/settings.toml` (e nas variáveis de ambiente
VERIFICADOR_*).

Os agentes buscam candidatos nas KBs (geradas das bases em data/sources) e decidem
com o LLM de [llm] (Anthropic, OpenAI, Google, IARA ou StackSpot; credenciais em
config/.secrets.toml).

Cada execução é gravada no histórico (data/output/runs/<data>_<run_id>/) e o
data/output/inferences.csv passa a ser a cópia da última. O painel lê esse histórico:
abri-lo não chama o modelo. Um novo teste se executa por aqui (--run) ou pelo painel
(aba Executar lote). Ctrl+C encerra o painel.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import pandas as pd
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field

from verificador.agents import AgentFactory, MissingCredentialsError
from verificador.config import PROJECT_ROOT, AppSettings, load_settings
from verificador.logging_config import LoggingConfigurator
from verificador.orchestration import AgentOrchestrator
from verificador.pipelines import (
    BatchInferencePipeline,
    BudgetItemLoader,
    OperationalMetrics,
    OperationalMetricsCalculator,
    RunHistory,
    RunManifest,
)

# --------------------------------------------------------------------------------------
# Parâmetros da execução. None = usar o valor do TOML.
# Caminhos relativos são resolvidos a partir da raiz do projeto.
# --------------------------------------------------------------------------------------
ENVIRONMENT: str | None = None  # "development", "test" ou "production"
SETTINGS_FILE: Path | None = None  # TOML de parâmetros alternativo
PROMPTS_FILE: Path | None = None  # TOML de prompts alternativo
INPUT_CSV: Path | None = None  # ex.: Path("data/input/outro.csv")
OUTPUT_DIR: Path | None = None  # ex.: Path("data/output/teste")
AGENT_ORDER: list[str] | None = None  # ex.: ["lpu", "material_banco", "nlpu_pricing"]

# Painel web (abre com a última execução gravada; não chama o modelo).
OPEN_PANEL: bool = True  # False: não sobe o painel (útil com --run)
RUN_PIPELINE: bool = False  # True: executa um novo teste toda vez (o mesmo que --run)
PANEL_HOST: str = "127.0.0.1"
PANEL_PORT: int = 8000  # se estiver ocupada, usa a próxima livre

SAMPLE_COLUMNS = [
    "item_id",
    "item_name",
    "status",
    "candidate_type",
    "candidate",
    "score",
    "executed_agents",
]


class InferenceApplication:
    """Monta as dependências a partir da configuração e executa o fluxo completo."""

    def __init__(self, settings: AppSettings) -> None:
        """Cria agentes, orquestrador, leitor, pipeline, histórico e calculadora de métricas.

        Args:
            settings: Configuração validada da aplicação.

        Raises:
            ValueError: Se algum agente da ordem configurada não puder ser criado.
            FileNotFoundError: Se a base de origem de algum agente não existir.
            MissingCredentialsError: Falta credencial de algum provedor usado.
        """
        self._settings = settings
        agents = AgentFactory(settings).create_chain()
        self._orchestrator = AgentOrchestrator(agents)
        self._loader = BudgetItemLoader(settings.dataset)
        self._pipeline = BatchInferencePipeline(
            orchestrator=self._orchestrator,
            pipeline_version=settings.pipeline.version,
            dataset_settings=settings.dataset,
            executed_agents_separator=settings.orchestrator.executed_agents_separator,
        )
        self._history = RunHistory(settings.paths)
        self._metrics = OperationalMetricsCalculator()

    def run(self) -> tuple[pd.DataFrame, OperationalMetrics, RunManifest]:
        """Carrega, infere, grava no histórico e calcula as métricas operacionais.

        Returns:
            Tupla com o DataFrame de resultados, as métricas operacionais da execução
            e os metadados da execução gravada no histórico.

        Raises:
            FileNotFoundError: Se o CSV de entrada não existir.
            DatasetValidationError: Se o CSV de entrada não atender ao contrato mínimo.
        """
        df_items = self._loader.load(self._settings.paths.input_csv)
        df_results = self._pipeline.run(df_items)
        manifest = self._history.save(df_results, self._settings, source="main.py")
        return df_results, self._metrics.calculate(df_results), manifest


class RunOverrides(BaseModel):
    """Sobrescritas da execução, vindas das variáveis do topo deste módulo."""

    model_config = ConfigDict(frozen=True)

    environment: str | None = None
    settings_file: Path | None = None
    prompts_file: Path | None = None
    input_csv: Path | None = None
    output_dir: Path | None = None
    agent_order: tuple[str, ...] | None = Field(default=None, min_length=1)

    @classmethod
    def from_module_variables(cls) -> RunOverrides:
        """Lê as variáveis de configuração definidas no topo do `main.py`.

        Returns:
            Sobrescritas com os valores das variáveis do módulo (None onde não houver).
        """
        return cls(
            environment=ENVIRONMENT,
            settings_file=SETTINGS_FILE,
            prompts_file=PROMPTS_FILE,
            input_csv=INPUT_CSV,
            output_dir=OUTPUT_DIR,
            agent_order=tuple(AGENT_ORDER) if AGENT_ORDER else None,
        )

    @staticmethod
    def _resolve(path: Path | None) -> Path | None:
        """Resolve caminho relativo a partir da raiz do projeto.

        Args:
            path: Caminho absoluto, relativo à raiz do projeto, ou None.

        Returns:
            O caminho absoluto, ou None se `path` for None.
        """
        if path is None:
            return None
        return path if path.is_absolute() else PROJECT_ROOT / path

    def load_settings(self) -> AppSettings:
        """Carrega o TOML e aplica as sobrescritas informadas.

        Returns:
            Configuração validada com as sobrescritas aplicadas.

        Raises:
            FileNotFoundError: Se algum dos TOMLs de configuração não existir.
            pydantic.ValidationError: Se a configuração resultante for inválida.
        """
        settings = load_settings(
            self._resolve(self.settings_file),
            self.environment,
            self._resolve(self.prompts_file),
        )
        return self.apply(settings)

    def apply(self, settings: AppSettings) -> AppSettings:
        """Devolve a configuração com as sobrescritas não nulas aplicadas.

        Args:
            settings: Configuração de base, normalmente lida do TOML.

        Returns:
            Nova configuração validada, ou a própria `settings` se não houver nada a
            sobrescrever.

        Raises:
            pydantic.ValidationError: Se as sobrescritas deixarem a configuração inválida.
        """
        paths = {
            key: self._resolve(value)
            for key, value in (("input_csv", self.input_csv), ("output_dir", self.output_dir))
            if value is not None
        }
        overrides: dict[str, dict[str, Any]] = {}
        if paths:
            overrides["paths"] = paths
        if self.agent_order:
            overrides["orchestrator"] = {"agent_order": self.agent_order}
        return settings.with_overrides(**overrides) if overrides else settings


class ExecutionRunner:
    """Abre o painel e, se pedido, executa antes um novo teste do pipeline."""

    def __init__(
        self,
        overrides: RunOverrides,
        open_panel: bool = False,
        run_pipeline: bool = False,
        panel_host: str = "127.0.0.1",
        panel_port: int = 8000,
    ) -> None:
        """Guarda as sobrescritas usadas na execução e as opções do painel.

        Args:
            overrides: Sobrescritas aplicadas sobre a configuração do TOML.
            open_panel: Se True, sobe o painel web e abre o navegador ao fim.
            run_pipeline: Se True, executa um novo teste do pipeline antes (chama o LLM).
            panel_host: Interface do servidor do painel.
            panel_port: Porta preferida do painel.
        """
        self._overrides = overrides
        self._open_panel = open_panel
        self._run_pipeline = run_pipeline
        self._panel_host = panel_host
        self._panel_port = panel_port

    @staticmethod
    def _describe_models(settings: AppSettings) -> str:
        """Linha que diz qual LLM cada agente da cascata vai usar.

        Args:
            settings: Configuração da execução.

        Returns:
            Texto com o modelo de cada agente da cascata.
        """
        models = ", ".join(
            f"{name}={settings.model_for(name)}" for name in settings.orchestrator.agent_order
        )
        return f"Modelos: {models}"

    def run(self) -> int:
        """Configura o logging, executa o pipeline (se pedido) e abre o painel.

        Sem `run_pipeline`, só abre o painel com a última execução gravada, sem chamar
        o modelo. Com `open_panel`, bloqueia servindo o painel até Ctrl+C.

        Returns:
            Código de saída do processo (0 em caso de sucesso).
        """
        settings = self._overrides.load_settings()
        LoggingConfigurator(settings.logging).configure()
        if not self._run_pipeline and not self._open_panel:
            logger.warning(
                "Nada a fazer: use --run para executar um novo teste (ou tire o --no-panel)."
            )
            return 2
        if self._run_pipeline:
            code = self._execute(settings)
            if code:
                return code
        else:
            history = RunHistory(settings.paths)
            history.import_legacy()  # resultado de antes do histórico vira a 1ª execução
            latest = history.latest()
            if latest:
                logger.info(
                    "Abrindo o painel com a última execução ({when}, {source}). "
                    "Para um novo teste: python main.py --run",
                    when=f"{latest.executed_at:%d/%m/%Y %H:%M}",
                    source=latest.source,
                )
            else:
                logger.info(
                    "Ainda não há execução gravada. Rode um teste pelo painel (Executar lote) "
                    "ou com python main.py --run."
                )
        if self._open_panel:
            try:
                from verificador.api.launcher import PanelLauncher
            except ImportError:
                logger.error('Painel web indisponível: instale com pip install -e ".[web]"')
                return 1
            return PanelLauncher(settings, self._panel_host, self._panel_port).run()
        return 0

    def _execute(self, settings: AppSettings) -> int:
        """Executa um novo teste do pipeline, grava no histórico e imprime o resumo.

        Args:
            settings: Configuração da execução.

        Returns:
            Código de saída (0 em caso de sucesso; 1 sem credencial do LLM).
        """
        logger.info("{models}", models=self._describe_models(settings))
        try:
            application = InferenceApplication(settings)
        except MissingCredentialsError as exc:
            logger.error("{error}", error=str(exc))
            return 1
        df_results, metrics, _manifest = application.run()

        with pd.option_context("display.max_colwidth", 42, "display.width", 200):
            table = df_results[SAMPLE_COLUMNS].to_string(index=False)
        logger.info("Amostra do resultado:\n{table}", table=table)
        logger.info("{report}", report=metrics.to_report())
        logger.info("Cópia da última execução em {path}", path=str(settings.paths.output_csv))
        return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Argumentos de linha de comando; os padrões são as variáveis do topo.

    Args:
        argv: Argumentos (None usa `sys.argv`).

    Returns:
        `run`, `port`, `host` e `open_panel` da execução.
    """
    parser = argparse.ArgumentParser(
        description=(
            "Abre o painel web com a última execução. Com --run, executa antes um novo "
            "teste do pipeline (chama o LLM) e grava no histórico."
        )
    )
    parser.add_argument(
        "--run",
        "-r",
        action="store_true",
        default=RUN_PIPELINE,
        help="executa um novo teste do pipeline e grava no histórico antes de abrir o painel",
    )
    parser.add_argument(
        "--port",
        "-p",
        type=int,
        default=PANEL_PORT,
        help=f"porta do painel web (padrão: {PANEL_PORT}; se ocupada, usa a próxima livre)",
    )
    parser.add_argument(
        "--host", default=PANEL_HOST, help=f"interface do painel (padrão: {PANEL_HOST})"
    )
    parser.add_argument(
        "--no-panel",
        dest="open_panel",
        action="store_false",
        default=OPEN_PANEL,
        help="não sobe o painel (use com --run para só executar)",
    )
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error(f"porta inválida: {args.port} (use 1 a 65535)")
    return args


if __name__ == "__main__":
    cli = parse_args()
    runner = ExecutionRunner(
        RunOverrides.from_module_variables(),
        open_panel=cli.open_panel,
        run_pipeline=cli.run,
        panel_host=cli.host,
        panel_port=cli.port,
    )
    try:
        raise SystemExit(runner.run())
    except KeyboardInterrupt:
        logger.info("Painel encerrado.")
