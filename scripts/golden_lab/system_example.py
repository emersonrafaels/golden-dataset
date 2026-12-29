"""Sistema de exemplo para o passo 7: uma linha de base sem LLM, para qualquer tipo de caso.

Funciona sem rede e serve de piso: se o seu sistema não a supera, o modelo não está
acrescentando nada. Copie este arquivo e troque o corpo de `predict` pela chamada ao seu
modelo, API ou regra:

    def predict(case):
        reply = meu_modelo(case["text"], case["context"])
        return reply.classe                                    # classificação, níveis, comparação
        return reply.rotulos                                   # multirrótulo: lista de nomes
        return [f"{e.tipo}={e.trecho}" for e in reply.itens]   # entidades
        return reply.classe, reply.resposta                    # resumo, chatbot, geração
        return [doc.id for doc in reply.documentos]            # busca, na ordem
        return {"label": "RESPONDER", "answer": reply.texto,
                "sources": reply.fontes}                       # RAG
        return {"numero": reply.numero, "total": reply.total}  # extração
        return [call.name for call in reply.tool_calls]        # ferramentas
"""

from __future__ import annotations

from pathlib import Path

from genai_eval import Output, baseline
from golden_io import LabError, load_cases, read_corpus, read_task

_state: dict = {}


def setup(folder: Path) -> None:
    """Roda uma vez antes do primeiro caso: carregue aqui modelo, catálogo ou cliente."""
    task = read_task(folder)
    # Só a memória pode ser consultada: o holdout existe para testar.
    memory = [
        (case.text, case.reference.label, case.reference.answer)
        for case in load_cases(folder, task)
        if case.split == "memory" and case.reference and case.reference.label in task.scored_labels
    ]
    try:
        _state["predict"] = baseline(task, read_corpus(folder), memory)
    except ValueError as exc:
        raise LabError(str(exc)) from exc


def predict(case: dict[str, str]) -> Output:
    """Responde um caso; recebe só `id`, `text` e `context`."""
    return _state["predict"](case)
