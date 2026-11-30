"""Configuração da aplicação (Dynaconf + Pydantic)."""

from verificador.config.settings import (
    PROJECT_ROOT,
    AgentSettings,
    AppSettings,
    KnowledgeBuilderSettings,
    LlmSettings,
    MatchingSettings,
    ModelPrice,
    PromptTemplateSettings,
    ProviderChoice,
    RetrievalSettings,
    SettingsLoader,
    load_settings,
    provider_missing_credentials,
)

__all__ = [
    "PROJECT_ROOT",
    "AgentSettings",
    "AppSettings",
    "KnowledgeBuilderSettings",
    "LlmSettings",
    "MatchingSettings",
    "ModelPrice",
    "PromptTemplateSettings",
    "ProviderChoice",
    "RetrievalSettings",
    "SettingsLoader",
    "load_settings",
    "provider_missing_credentials",
]
