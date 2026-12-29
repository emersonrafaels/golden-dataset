"""Agentes por tarefa: criar, experimentar e testar contra um Golden Dataset.

Um agente é um tipo de caso (classificação, entidades, busca, resumo...), um modelo e as
instruções. As classes, a base de apoio e os exemplos vêm do Golden Dataset; a referência dos
casos testados nunca chega ao agente.
"""

from verificador.task_agents.config import AgentConfig, AgentStore, MissingCredentialsError
from verificador.task_agents.prompting import AgentContext, AgentPrompt, build_prompt
from verificador.task_agents.runner import (
    AgentAnswer,
    AgentRunner,
    ContentJudge,
    require_credentials,
    usage_of,
)

__all__ = [
    "AgentAnswer",
    "AgentConfig",
    "AgentContext",
    "AgentPrompt",
    "AgentRunner",
    "AgentStore",
    "ContentJudge",
    "MissingCredentialsError",
    "build_prompt",
    "require_credentials",
    "usage_of",
]
