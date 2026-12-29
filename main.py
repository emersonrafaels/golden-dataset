"""Ponto de entrada: abre o painel ou testa um agente pelo terminal.

Uso:
    python main.py                                       # abre o painel
    python main.py --port 8080                           # em outra porta
    python main.py --agent "Triagem" --dataset v1        # testa um agente, sem abrir o painel
    python main.py --agent "Triagem" --dataset v1 --split dev --judge anthropic:<modelo>

No painel, a pessoa constrói um Golden Dataset para o seu caso (classificação, multirrótulo,
níveis, comparação, entidades, busca, RAG, chatbot, resumo, geração, campos ou ferramentas),
cria agentes e mede cada um contra uma versão congelada.

O teste pelo terminal usa os mesmos agentes (`data/agents`) e versões (`data/golden/lab`) e
grava o relatório no mesmo lugar. O código de saída serve de gate num pipeline: 0 se
aprovado (ou no conjunto de desenvolvimento, que não decide), 1 nos demais casos.

Só o teste chama o LLM. Provedores e modelos ficam em `config/settings.toml`; as credenciais,
em `config/.secrets.toml` ou no ambiente. Ctrl+C encerra o painel.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from typing import Any

from loguru import logger

from verificador.config import AppSettings, load_settings
from verificador.golden.genai import KINDS, SUITES, percent
from verificador.golden.lab import LabSplit
from verificador.logging_config import LoggingConfigurator

PANEL_HOST = "127.0.0.1"
PANEL_PORT = 8000  # se estiver ocupada, usa a próxima livre
DECISIONS = {"APPROVED": "✓ APROVAR", "BLOCKED": "✕ BLOQUEAR", "COLLECT_MORE": "… COLETAR MAIS"}


def run_agent_test(
    settings: AppSettings, agent: str, dataset: str, split: LabSplit, judge: str | None
) -> int:
    """Testa um agente salvo contra uma versão congelada e imprime o relatório.

    Args:
        settings: Configuração da aplicação.
        agent: Nome ou ID do agente.
        dataset: Versão congelada ("v1", "v2"...).
        split: Conjunto testado.
        judge: LLM que confere o conteúdo das respostas em texto livre, se houver.

    Returns:
        Código de saída: 0 se aprovado ou em desenvolvimento, 1 nos demais casos, 2 se o teste
        não pôde começar.
    """
    from verificador.api.lab import GoldenLabService
    from verificador.llm import LlmClient
    from verificador.task_agents import AgentStore

    agents = AgentStore(settings.paths.agents_dir)
    service = GoldenLabService(settings, agents, LlmClient(settings.llm))
    try:
        report = service.test_agent(dataset, agents.find(agent), split, judge)
    except (KeyError, ValueError) as exc:
        logger.error("{error}", error=exc.args[0] if exc.args else exc)
        return 2
    assert report is not None  # só um teste do painel pode ser interrompido
    print_report(report, KINDS[service.version(dataset)["task"]["kind"]])
    return 0 if report["decision"] in (None, "APPROVED") else 1


def print_report(report: dict[str, Any], kind: Any) -> None:
    """Imprime as métricas, os erros e a decisão.

    Args:
        report: Relatório do teste.
        kind: Tipo de caso, com os nomes das métricas.
    """
    print(f"\n{report['system']} × {report['version']} ({report['split']})\n")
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
            print(f"    {kind.metrics[metric]}: {value:.2f}")
    print(f"Erros impeditivos: {report['critical_errors']}")
    for item in report["items"]:
        if item["ok"] is False:
            mark = "‼" if item["critical"] else "✕"
            print(f"  {mark} {item['id']}: {'; '.join(item['notes'])}")
    if usage := report["usage"]:
        cost = "sem preço configurado" if usage["cost_usd"] is None else f"US$ {usage['cost_usd']}"
        print(
            f"Consumo: {usage['calls']} chamadas ({usage['cached']} do cache), "
            f"{usage['input_tokens']} tokens de entrada, {usage['output_tokens']} de saída, {cost}"
        )
    print(f"\n{DECISIONS.get(report['decision'], 'Desenvolvimento: quem decide é o holdout.')}")
    for reason in report["reasons"]:
        print(f"  {reason}")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Argumentos de linha de comando.

    Args:
        argv: Argumentos (None usa `sys.argv`).

    Returns:
        `host` e `port` do painel, ou `agent`, `dataset`, `split` e `judge` do teste.
    """
    parser = argparse.ArgumentParser(
        description="Abre o painel. Com --agent e --dataset, testa um agente pelo terminal."
    )
    parser.add_argument(
        "--port", "-p", type=int, default=PANEL_PORT, help=f"porta do painel ({PANEL_PORT})"
    )
    parser.add_argument("--host", default=PANEL_HOST, help=f"interface do painel ({PANEL_HOST})")
    parser.add_argument("--agent", "-a", help="nome ou ID do agente a testar (chama o LLM)")
    parser.add_argument("--dataset", "-d", help="versão congelada: v1, v2...")
    parser.add_argument("--split", choices=("holdout", "dev"), default="holdout")
    parser.add_argument("--judge", help="modelo que confere respostas em texto livre")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error(f"porta inválida: {args.port} (use 1 a 65535)")
    if bool(args.agent) != bool(args.dataset):
        parser.error("--agent e --dataset andam juntos")
    if args.judge and not args.agent:
        parser.error("--judge só vale com --agent")
    return args


def main(argv: Sequence[str] | None = None, settings: AppSettings | None = None) -> int:
    """Abre o painel ou testa um agente.

    Args:
        argv: Argumentos (None usa `sys.argv`).
        settings: Configuração; None carrega o TOML.

    Returns:
        Código de saída do processo.
    """
    args = parse_args(argv)
    settings = settings or load_settings()
    LoggingConfigurator(settings.logging).configure()
    if args.agent:
        return run_agent_test(settings, args.agent, args.dataset, LabSplit(args.split), args.judge)
    try:
        from verificador.api.launcher import PanelLauncher
    except ImportError:
        logger.error('Painel web indisponível: instale com pip install -e ".[web]"')
        return 1
    return PanelLauncher(settings, args.host, args.port).run()


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # o terminal do Windows nem sempre é UTF-8
        stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        logger.info("Painel encerrado.")
