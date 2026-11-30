"""Linha de comando das bases de conhecimento.

Uso:
    python -m verificador.knowledge build              # reconstrói e publica todas as KBs
    python -m verificador.knowledge status             # KB publicada está em dia com a base?
    python -m verificador.knowledge search "parede removível" [--agent lpu] [-k 5]
"""

from __future__ import annotations

import argparse
import sys

from verificador.config import load_settings
from verificador.knowledge.repository import KnowledgeBaseRepository


def main(argv: list[str] | None = None) -> int:
    """Lê os argumentos e executa o comando pedido.

    Args:
        argv: Argumentos da linha de comando (None usa `sys.argv`).

    Returns:
        Código de saída do processo.
    """
    parser = argparse.ArgumentParser(prog="python -m verificador.knowledge")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("build", help="reconstrói e publica as KBs a partir das bases de origem")
    commands.add_parser("status", help="mostra se cada KB está em dia com a base de origem")
    search = commands.add_parser("search", help="busca candidatos nas KBs (sem LLM)")
    search.add_argument("query", help="descrição do item do orçamento")
    search.add_argument("--agent", help="só a KB deste agente")
    search.add_argument("-k", type=int, default=5, help="candidatos por KB")
    args = parser.parse_args(argv)

    settings = load_settings()
    repository = KnowledgeBaseRepository(settings)

    if args.command == "build":
        for kb in repository.build_all():
            curated = sum(i.enrichment == "curated" for i in kb.items)
            print(
                f"{kb.agent:<15} {len(kb.items):>3} itens ({curated} curados)  versão {kb.version}"
            )
        return 0

    if args.command == "status":
        for agent in settings.agents:
            status = repository.status(agent)
            state = (
                "em dia"
                if status.up_to_date
                else ("desatualizada" if status.published else "não publicada")
            )
            print(f"{agent:<15} {state}")
        return 0

    agents = [args.agent] if args.agent else list(settings.orchestrator.agent_order)
    for agent in agents:
        print(f"\n== {settings.agents[agent].display_name} ==")
        for c in repository.retriever(agent).search(args.query, args.k):
            print(
                f"{c.rank:>2}. {c.item.code:<9} {c.item.technical_name:<55} "
                f"rrf={c.score:.3f} bm25={c.lexical_score:.2f} cos={c.semantic_score:.2f}"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
