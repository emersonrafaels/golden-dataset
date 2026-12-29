"""Tipos de caso e regras de avaliação do Golden Lab, lidos do kit de scripts.

A implementação é uma só, `scripts/golden_lab/genai_eval.py`: o painel e os scripts que a
pessoa leva para outros projetos dão sempre a mesma nota. O kit não depende deste pacote;
por isso é o pacote que o importa, pelo caminho do arquivo.
"""

from __future__ import annotations

import importlib.util
import sys
from types import ModuleType

from verificador.config import PROJECT_ROOT

KIT_ROOT = PROJECT_ROOT / "scripts" / "golden_lab"
_NAME = "verificador.golden._genai_eval"


def _load() -> ModuleType:
    """Importa o módulo do kit.

    Returns:
        Módulo carregado.

    Raises:
        ImportError: Se a pasta do kit não estiver no projeto.
    """
    path = KIT_ROOT / "genai_eval.py"
    spec = importlib.util.spec_from_file_location(_NAME, path)
    if spec is None or spec.loader is None or not path.exists():
        raise ImportError(f"o Golden Lab precisa de {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[_NAME] = module  # as dataclasses procuram o próprio módulo aqui
    spec.loader.exec_module(module)
    return module


_module = _load()

ERROR = _module.ERROR
KINDS = _module.KINDS
SUITES = _module.SUITES
Output = _module.Output
Spec = _module.Spec
answer_issues = _module.answer_issues
answer_key = _module.answer_key
answer_overlap = _module.answer_overlap
baseline = _module.baseline
cases_needed = _module.cases_needed
evaluate = _module.evaluate
leak_key = _module.leak_key
normalize = _module.normalize
parse_items = _module.parse_items
percent = _module.percent
plain_answer = _module.plain_answer
score_case = _module.score_case
search = _module.search
to_output = _module.to_output
wilson_interval = _module.wilson_interval
