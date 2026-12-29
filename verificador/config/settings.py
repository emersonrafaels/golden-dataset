"""Carregamento e validação das configurações do pipeline.

O Dynaconf lê o `config/settings.toml` (com ambientes e sobrescrita por variáveis de
ambiente) e os modelos Pydantic abaixo validam e tipam o resultado. O restante do
código só conhece `AppSettings`, nunca o objeto do Dynaconf.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Self

from dynaconf import Dynaconf
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SETTINGS_FILE = PROJECT_ROOT / "config" / "settings.toml"
DEFAULT_PROMPTS_FILE = PROJECT_ROOT / "config" / "prompts.toml"
DEFAULT_SECRETS_FILE = PROJECT_ROOT / "config" / ".secrets.toml"
ENV_PREFIX = "VERIFICADOR"

# Chaves de config/.secrets.toml -> variável de ambiente lida pelo SDK/provedor.
SECRETS: dict[str, str] = {
    "anthropic_api_key": "ANTHROPIC_API_KEY",
    "openai_api_key": "OPENAI_API_KEY",
    "gemini_api_key": "GEMINI_API_KEY",
    "iara_client_id": "IARA_CLIENT_ID",
    "iara_client_secret": "IARA_CLIENT_SECRET",
    "iara_access_token": "IARA_ACCESS_TOKEN",
    "stackspot_client_id": "STACKSPOT_CLIENT_ID",
    "stackspot_client_secret": "STACKSPOT_CLIENT_SECRET",
    "stackspot_realm": "STACKSPOT_REALM",
    "stackspot_account_id": "STACKSPOT_ACCOUNT_ID",
}
# Variáveis que cada provedor precisa (todas) para funcionar.
PROVIDER_ENV_VARS: dict[str, tuple[str, ...]] = {
    "anthropic": ("ANTHROPIC_API_KEY",),
    "openai": ("OPENAI_API_KEY",),
    "google": ("GEMINI_API_KEY",),
    "iara": ("IARA_CLIENT_ID", "IARA_CLIENT_SECRET"),
    "stackspot": ("STACKSPOT_CLIENT_ID", "STACKSPOT_CLIENT_SECRET", "STACKSPOT_REALM"),
}


def provider_missing_credentials(provider: str) -> list[str]:
    """Variáveis de credencial de um provedor que não estão no ambiente.

    Args:
        provider: Nome do provedor (ex.: "anthropic", "stackspot").

    Returns:
        Variáveis ausentes; vazio se o provedor não exige nenhuma ou já está configurado.
    """
    return [var for var in PROVIDER_ENV_VARS.get(provider, ()) if not os.getenv(var)]


class _FrozenModel(BaseModel):
    """Base das seções de configuração: imutáveis e sem chaves desconhecidas."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class PipelineSettings(_FrozenModel):
    """Identificação do pipeline, gravada em cada linha de saída."""

    name: str = Field(min_length=1)
    version: str = Field(min_length=1)


class PathSettings(_FrozenModel):
    """Caminhos de entrada e saída, das bases de origem, das KBs geradas e do gabarito."""

    input_csv: Path
    output_dir: Path
    output_csv_name: str = Field(min_length=1)
    output_parquet_name: str = Field(min_length=1)
    sources_dir: Path = Field(
        default=Path("data/sources"),
        validate_default=True,
        description="bases de itens de origem (como no banco): nome técnico, unidade e atributos",
    )
    knowledge_base_dir: Path = Field(
        default=Path("data/knowledge_bases"),
        validate_default=True,
        description="KBs enriquecidas publicadas pelo Knowledge Builder, uma por agente",
    )
    golden_csv: Path = Field(default=Path("data/golden/golden_labels.csv"), validate_default=True)
    golden_lab_dir: Path = Field(
        default=Path("data/golden/lab"),
        validate_default=True,
        description="versões congeladas do Golden Lab e os testes de cada uma",
    )
    agents_dir: Path = Field(
        default=Path("data/agents"),
        validate_default=True,
        description="agentes criados no painel, um JSON por agente",
    )

    @field_validator(
        "input_csv",
        "output_dir",
        "sources_dir",
        "knowledge_base_dir",
        "golden_csv",
        "golden_lab_dir",
        "agents_dir",
        mode="after",
    )
    @classmethod
    def _resolve_relative_to_project(cls, value: Path) -> Path:
        """Caminhos relativos passam a valer a partir da raiz do projeto.

        Args:
            value: Caminho lido da configuração.

        Returns:
            Caminho absoluto.
        """
        return value if value.is_absolute() else PROJECT_ROOT / value

    @property
    def output_csv(self) -> Path:
        """Caminho completo do CSV de saída."""
        return self.output_dir / self.output_csv_name

    @property
    def output_parquet(self) -> Path:
        """Caminho completo do Parquet de saída."""
        return self.output_dir / self.output_parquet_name


class DatasetSettings(_FrozenModel):
    """Leitura do CSV de itens de orçamento."""

    id_column: str = "item_id"
    name_column: str = "item_name"
    unit_column: str | None = "unit"
    separator: str = ","
    encoding: str = "utf-8"


class OrchestratorSettings(_FrozenModel):
    """Ordem dos agentes na cascata e formatação da trilha de execução."""

    agent_order: tuple[str, ...] = Field(min_length=1)
    executed_agents_separator: str = " > "

    @field_validator("agent_order", mode="after")
    @classmethod
    def _no_duplicates(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        """Rejeita agentes repetidos na ordem da cascata.

        Args:
            value: Nomes dos agentes na ordem configurada.

        Returns:
            A própria ordem, quando válida.

        Raises:
            ValueError: Se algum agente aparecer mais de uma vez.
        """
        if len(set(value)) != len(value):
            raise ValueError(f"ordem de agentes com repetição: {list(value)}")
        return value


class AgentSettings(_FrozenModel):
    """Parâmetros de um agente de match contextual e da base que ele consulta."""

    model: str | None = Field(
        default=None,
        description='"provedor:modelo" deste agente (ex.: "stackspot:<id>"); None usa llm.model',
    )
    display_name: str = Field(min_length=1, description="nome nos prompts e nos logs")
    panel_name: str | None = Field(
        default=None, min_length=1, description="nome no painel web; None usa display_name"
    )
    threshold: float = Field(ge=0.0, le=1.0)
    catalog: str = Field(min_length=1, description="nome do catálogo exibido nos prompts")
    source: str = Field(
        min_length=1, description="CSV da base de itens de origem em paths.sources_dir"
    )
    knowledge_base: str = Field(
        min_length=1, description="JSON da KB gerada em paths.knowledge_base_dir"
    )

    @property
    def label(self) -> str:
        """Nome do catálogo no painel."""
        return self.panel_name or self.display_name


class KnowledgeBuilderSettings(_FrozenModel):
    """Knowledge Builder mock: onde estão as regras e quando reconstruir as KBs."""

    auto_build: bool = Field(
        default=True,
        description="reconstrói a KB quando a base de origem, a curadoria ou as regras mudam",
    )
    rules_file: Path = Field(default=Path("config/knowledge_builder.toml"), validate_default=True)
    curated_enrichment: Path = Field(
        default=Path("data/sources/curated_enrichment.json"), validate_default=True
    )

    @field_validator("rules_file", "curated_enrichment", mode="after")
    @classmethod
    def _resolve_relative_to_project(cls, value: Path) -> Path:
        """Caminhos relativos passam a valer a partir da raiz do projeto.

        Args:
            value: Caminho lido da configuração.

        Returns:
            Caminho absoluto.
        """
        return value if value.is_absolute() else PROJECT_ROOT / value


class RetrievalSettings(_FrozenModel):
    """Busca de candidatos na KB: BM25 (léxico) + embedding fake (n-gramas), fundidos por RRF."""

    top_k: int = Field(default=10, ge=1, le=100, description="candidatos recuperados por agente")
    bm25_k1: float = Field(default=1.5, gt=0.0)
    bm25_b: float = Field(default=0.75, ge=0.0, le=1.0)
    embedding_dim: int = Field(default=1024, ge=64, le=65536)
    char_ngram_min: int = Field(default=3, ge=1, le=6)
    char_ngram_max: int = Field(default=4, ge=1, le=8)
    rrf_k: int = Field(default=60, ge=1, description="constante do Reciprocal Rank Fusion")
    lexical_weight: float = Field(default=0.5, ge=0.0, le=1.0)
    semantic_weight: float = Field(default=0.5, ge=0.0, le=1.0)
    min_semantic_score: float = Field(
        default=0.2,
        ge=-1.0,
        le=1.0,
        description="candidato sem termo em comum só entra com cosseno >= este piso",
    )

    @model_validator(mode="after")
    def _check_ranges(self) -> Self:
        """Valida o intervalo de n-gramas e os pesos da fusão.

        Returns:
            A própria configuração, quando válida.

        Raises:
            ValueError: Se char_ngram_min > char_ngram_max ou se os pesos somarem 0.
        """
        if self.char_ngram_min > self.char_ngram_max:
            raise ValueError("char_ngram_min deve ser menor ou igual a char_ngram_max")
        if self.lexical_weight + self.semantic_weight == 0:
            raise ValueError("lexical_weight + semantic_weight deve ser maior que 0")
        return self


class MatchingSettings(_FrozenModel):
    """Regras da normalização textual e do score simulado dos mocks."""

    dice_weight: float = Field(ge=0.0, le=1.0)
    coverage_weight: float = Field(ge=0.0, le=1.0)
    score_decimals: int = Field(default=4, ge=1, le=8)
    stopwords: frozenset[str] = frozenset()
    unit_aliases: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _weights_sum_to_one(self) -> Self:
        """Exige que os pesos de Dice e de cobertura somem 1.

        Returns:
            A própria configuração, quando válida.

        Raises:
            ValueError: Se `dice_weight + coverage_weight` for diferente de 1.
        """
        if abs(self.dice_weight + self.coverage_weight - 1.0) > 1e-9:
            raise ValueError("dice_weight + coverage_weight deve ser igual a 1")
        return self


class ModelPrice(_FrozenModel):
    """Preço de um modelo em dólares por milhão de tokens."""

    input: float = Field(ge=0.0, description="US$ por milhão de tokens de entrada")
    output: float = Field(ge=0.0, description="US$ por milhão de tokens de saída")


class ProviderChoice(_FrozenModel):
    """Provedor oferecido no seletor do painel, com os modelos sugeridos e os preços."""

    label: str = Field(min_length=1)
    models: tuple[str, ...] = Field(
        default=(),
        description='ids sugeridos (sem o prefixo "provedor:"); o painel aceita também outros',
    )
    model_hint: str = Field(
        default="", description="dica do campo de modelo digitado (ex.: o que é o id no StackSpot)"
    )
    pricing: dict[str, ModelPrice] = Field(
        default_factory=dict, description="preço por id de modelo, para o custo das execuções"
    )


class LlmSettings(_FrozenModel):
    """Chamada aos provedores de LLM (formato "provedor:modelo", como no Atest.AI)."""

    default_provider: str = Field(default="anthropic", min_length=1)
    model: str = Field(
        default="anthropic:claude-opus-5-5",
        min_length=1,
        description="modelo padrão; cada agente pode sobrescrever em agents.<nome>.model",
    )
    fallback_model: str = Field(
        default="", description="usado só em erro transitório do modelo principal; vazio desliga"
    )
    max_tokens: int = Field(default=2000, ge=64, le=128000)
    effort: str = Field(
        default="medium",
        pattern="^(|low|medium|high|xhigh|max)$",
        description="vazio = padrão do modelo",
    )
    timeout_s: float = Field(default=120, gt=0)
    max_retries: int = Field(default=4, ge=0, le=10)
    use_disk_cache: bool = Field(
        default=True,
        description="não paga duas vezes pela mesma requisição (mesmo prompt e modelo)",
    )
    cache_dir: Path = Field(default=Path(".cache/llm"), validate_default=True)
    provider_options: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        description="opções por provedor, repassadas à fábrica ([llm.provider_options.<nome>])",
    )
    usd_brl: float = Field(
        default=0.0, ge=0.0, description="cotação para mostrar o custo em reais; 0 = só em dólar"
    )
    providers: dict[str, ProviderChoice] = Field(
        default_factory=dict,
        description="provedores e modelos do seletor do painel ([llm.providers.<nome>])",
    )

    @field_validator("cache_dir", mode="after")
    @classmethod
    def _resolve_relative_to_project(cls, value: Path) -> Path:
        """Caminho relativo passa a valer a partir da raiz do projeto.

        Args:
            value: Caminho lido da configuração.

        Returns:
            Caminho absoluto.
        """
        return value if value.is_absolute() else PROJECT_ROOT / value


class LoggingSettings(_FrozenModel):
    """Nível e formato do logging."""

    level: str = "INFO"
    format: str = Field(default="json", pattern="^(json|text)$")


class PromptTemplateSettings(_FrozenModel):
    """Prompt de um agente: instrução de sistema e mensagem do usuário (pt-BR)."""

    system: str = Field(min_length=1)
    user: str = Field(min_length=1)


class PromptsSettings(_FrozenModel):
    """Prompts de todos os agentes e o formato de resposta comum."""

    response_format: str = Field(min_length=1)
    agents: dict[str, PromptTemplateSettings]


class AppSettings(_FrozenModel):
    """Configuração completa e validada da aplicação."""

    pipeline: PipelineSettings
    paths: PathSettings
    dataset: DatasetSettings
    orchestrator: OrchestratorSettings
    agents: dict[str, AgentSettings]
    matching: MatchingSettings
    knowledge_builder: KnowledgeBuilderSettings = Field(default_factory=KnowledgeBuilderSettings)
    retrieval: RetrievalSettings = Field(default_factory=RetrievalSettings)
    llm: LlmSettings = Field(default_factory=LlmSettings)
    prompts: PromptsSettings
    logging: LoggingSettings

    @model_validator(mode="after")
    def _order_references_configured_agents(self) -> Self:
        """Todo agente da ordem precisa de parâmetros e de prompt configurados.

        Returns:
            A própria configuração, quando válida.

        Raises:
            ValueError: Se algum agente da ordem não tiver bloco `[agents.<nome>]`
                ou `[prompts.agents.<nome>]`.
        """
        order = self.orchestrator.agent_order
        missing = [name for name in order if name not in self.agents]
        if missing:
            raise ValueError(f"agent_order cita agente(s) sem bloco [agents.<nome>]: {missing}")
        no_prompt = [name for name in order if name not in self.prompts.agents]
        if no_prompt:
            raise ValueError(
                f"agent_order cita agente(s) sem bloco [prompts.agents.<nome>]: {no_prompt}"
            )
        return self

    def model_for(self, agent_name: str) -> str:
        """Modelo ("provedor:modelo") usado por um agente.

        Args:
            agent_name: Nome do agente.

        Returns:
            O modelo do bloco do agente, ou `llm.model` se ele não definir um.
        """
        return self.agents[agent_name].model or self.llm.model

    def provider_of(self, model: str) -> str:
        """Nome do provedor de um modelo "provedor:modelo" (sem prefixo, o padrão).

        Args:
            model: Modelo no formato "provedor:modelo" ou só o id.

        Returns:
            Nome do provedor em minúsculas.
        """
        if ":" in model:
            return model.split(":", 1)[0].strip().lower()
        return self.llm.default_provider

    def missing_credentials(self) -> list[str]:
        """Variáveis de credencial que faltam para os modelos da cascata.

        Returns:
            Nomes das variáveis de ambiente ausentes (vazio quando está tudo configurado).
        """
        providers = sorted(
            {self.provider_of(self.model_for(name)) for name in self.orchestrator.agent_order}
        )
        missing = [var for p in providers for var in provider_missing_credentials(p)]
        return list(dict.fromkeys(missing))

    def provider_choices(self) -> list[dict[str, Any]]:
        """Provedores do seletor do painel, com modelos sugeridos e credenciais.

        Returns:
            Um registro por provedor de `[llm.providers]`, na ordem do TOML: id, rótulo,
            modelos sugeridos, dica do modelo digitado, variáveis de credencial e as que
            faltam.
        """
        return [
            {
                "id": name,
                "label": choice.label,
                "models": list(choice.models),
                "model_hint": choice.model_hint,
                "credentials": list(PROVIDER_ENV_VARS.get(name, ())),
                "missing_credentials": provider_missing_credentials(name),
                "pricing": {m: p.model_dump() for m, p in choice.pricing.items()},
            }
            for name, choice in self.llm.providers.items()
        ]

    def with_overrides(self, **sections: dict[str, Any]) -> AppSettings:
        """Devolve uma cópia validada com seções parcialmente sobrescritas.

        Exemplo: `settings.with_overrides(orchestrator={"agent_order": ["lpu"]})`.

        Args:
            **sections: Seções a sobrescrever, cada uma com o dicionário dos campos
                alterados; os demais campos da seção são mantidos.

        Returns:
            Nova configuração validada.

        Raises:
            pydantic.ValidationError: Se o resultado for uma configuração inválida.
        """
        data = self.model_dump()
        for section, values in sections.items():
            data[section] = {**data[section], **values}
        return AppSettings.model_validate(data)


class SettingsLoader:
    """Lê os TOMLs com o Dynaconf e converte o resultado em `AppSettings`.

    São dois arquivos: `settings.toml` (parâmetros) e `prompts.toml` (prompts em
    pt-BR). Ambos aceitam ambientes e sobrescrita por variáveis de ambiente. O
    `config/.secrets.toml` (fora do git), quando existe, também é lido: as chaves de
    `SECRETS` viram variáveis de ambiente e não entram em `AppSettings`, para não
    aparecerem em logs nem no painel.
    """

    def __init__(
        self,
        settings_file: Path = DEFAULT_SETTINGS_FILE,
        env: str | None = None,
        prompts_file: Path = DEFAULT_PROMPTS_FILE,
    ) -> None:
        """Guarda os arquivos e o ambiente a carregar.

        Args:
            settings_file: TOML de parâmetros.
            env: Ambiente do Dynaconf (`development`, `test` ou `production`). Se
                None, vale `VERIFICADOR_ENV` ou o padrão do Dynaconf.
            prompts_file: TOML de prompts.
        """
        self._files = (settings_file, prompts_file)
        self._env = env

    def load(self) -> AppSettings:
        """Carrega, aplica ambiente e variáveis de ambiente, e valida.

        Returns:
            Configuração completa e validada.

        Raises:
            FileNotFoundError: Se algum dos TOMLs não existir.
            pydantic.ValidationError: Se a configuração lida for inválida.
        """
        for file in self._files:
            if not file.exists():
                raise FileNotFoundError(f"arquivo de configuração não encontrado: {file}")
        files = [str(file) for file in self._files]
        if DEFAULT_SECRETS_FILE.exists():
            files.append(str(DEFAULT_SECRETS_FILE))
        options: dict[str, Any] = {
            "settings_files": files,
            "environments": True,
            "envvar_prefix": ENV_PREFIX,
            "env_switcher": f"{ENV_PREFIX}_ENV",
        }
        if self._env:
            options["env"] = self._env
        raw = self._lower_keys(Dynaconf(**options).as_dict())
        export_secrets(raw)
        # Mantém só as seções conhecidas: o Dynaconf também expõe chaves internas
        # (por exemplo, o próprio VERIFICADOR_ENV).
        sections = {k: v for k, v in raw.items() if k in AppSettings.model_fields}
        return AppSettings.model_validate(sections)

    @classmethod
    def _lower_keys(cls, value: Any) -> Any:
        """O Dynaconf devolve chaves de primeiro nível em maiúsculas; normaliza tudo.

        Args:
            value: Valor lido do Dynaconf (dicionários são percorridos recursivamente).

        Returns:
            O mesmo valor, com todas as chaves de dicionário em minúsculas.
        """
        if isinstance(value, dict):
            return {str(k).lower(): cls._lower_keys(v) for k, v in value.items()}
        return value


def export_secrets(raw: dict[str, Any]) -> None:
    """Copia os segredos lidos dos TOMLs para variáveis de ambiente, sem sobrescrever.

    Os SDKs (Anthropic, OpenAI) e os provedores (IARA, StackSpot) leem as credenciais
    do ambiente; uma variável já definida tem precedência sobre o arquivo.

    Args:
        raw: Configuração lida pelo Dynaconf, com chaves em minúsculas.
    """
    for secret, variable in SECRETS.items():
        value = raw.get(secret)
        if value and not os.getenv(variable):
            os.environ[variable] = str(value)


def load_settings(
    settings_file: Path | None = None,
    env: str | None = None,
    prompts_file: Path | None = None,
) -> AppSettings:
    """Atalho para `SettingsLoader(...).load()`.

    Args:
        settings_file: TOML de parâmetros. Se None, usa `config/settings.toml`.
        env: Ambiente do Dynaconf. Se None, vale `VERIFICADOR_ENV` ou o padrão.
        prompts_file: TOML de prompts. Se None, usa `config/prompts.toml`.

    Returns:
        Configuração completa e validada.

    Raises:
        FileNotFoundError: Se algum dos TOMLs não existir.
        pydantic.ValidationError: Se a configuração lida for inválida.
    """
    return SettingsLoader(
        settings_file or DEFAULT_SETTINGS_FILE, env, prompts_file or DEFAULT_PROMPTS_FILE
    ).load()
