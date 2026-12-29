"""Liga um agente deste repositório ao passo 7, com LLM.

Lê o `agent.json` da pasta de trabalho, no mesmo formato dos agentes salvos pelo painel em
`data/agents/`, e responde cada caso com ele. Consome tokens: uma chamada por caso. Usa as
credenciais de `config/`. Só funciona neste repositório; nos seus projetos, parta do
`system_example.py`.

    {"name": "Triagem", "kind": "classification", "model": "anthropic:<modelo>",
     "instructions": "Você classifica textos...", "examples": 3}

    python step7_test.py --dir meu_golden --system system_agent.py
"""

from __future__ import annotations

import sys
from pathlib import Path

from genai_eval import Output
from golden_io import LabError, load_cases, read_corpus, read_task

_state: dict = {}


def setup(folder: Path) -> None:
    """Monta o agente uma vez, com as classes, a base de apoio e a memória da pasta."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # raiz do repositório
    from verificador.config import load_settings
    from verificador.llm import LlmClient
    from verificador.task_agents import (
        AgentConfig,
        AgentContext,
        AgentRunner,
        require_credentials,
    )
    from verificador.task_agents.prompting import Example, field_names

    path = folder / "agent.json"
    if not path.exists():
        raise LabError(f"crie {path} com name, kind, model e instructions")
    task = read_task(folder)
    references = [(c, c.reference) for c in load_cases(folder, task) if c.reference]
    context = AgentContext(
        spec=task,
        corpus=read_corpus(folder),
        examples=[
            Example(c.text, c.context, vote.label, vote.answer)
            for c, vote in references
            if c.split == "memory"
        ],
        rubric=(folder / "rubric.md").read_text(encoding="utf-8"),
        field_names=field_names(vote.answer for _, vote in references),
    )
    settings = load_settings()
    try:
        agent = AgentConfig.model_validate_json(path.read_text(encoding="utf-8"))
        require_credentials(settings, agent.model)
        _state["runner"] = AgentRunner(LlmClient(settings.llm), agent, context)
    except ValueError as exc:
        raise LabError(f"{path}: {exc}") from exc


def predict(case: dict[str, str]) -> Output:
    """Responde um caso; uma falha do provedor vira erro técnico do teste."""
    output = _state["runner"].answer(case["text"], case["context"]).output
    return Output(**vars(output))  # a classe do kit, igual à do repositório
