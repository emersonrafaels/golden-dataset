"""Testes da linha de comando do main.py."""

from __future__ import annotations

from typing import Any

import pytest

from main import PANEL_HOST, PANEL_PORT, main, parse_args
from tests.fakes import ScriptedProvider, solve
from verificador.config import AppSettings
from verificador.task_agents import AgentConfig, AgentStore

LAB = "/api/golden-lab"


def test_opens_the_panel_by_default() -> None:
    args = parse_args([])
    assert (args.port, args.host, args.agent) == (PANEL_PORT, PANEL_HOST, None)
    args = parse_args(["-p", "9000", "--host", "0.0.0.0"])
    assert (args.port, args.host) == (9000, "0.0.0.0")


@pytest.mark.parametrize(
    "argv", [["--port", "70000"], ["--agent", "x"], ["--dataset", "v1"], ["--judge", "a:b"]]
)
def test_rejects_invalid_arguments(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        parse_args(argv)


def test_agent_test_runs_from_the_terminal(
    isolated: AppSettings, client: Any, llm: ScriptedProvider, capsys: pytest.CaptureFixture[str]
) -> None:
    draft = client.get(f"{LAB}/example").json()
    audit = client.post(f"{LAB}/audit", json=draft).json()
    client.post(f"{LAB}/versions", json=solve(draft, audit["audit_sample"]))
    AgentStore(isolated.paths.agents_dir).save(
        AgentConfig(
            name="Triagem", kind="classification", model="test:x", instructions="Classifique"
        )
    )

    assert main(["--agent", "triagem", "--dataset", "v1"], isolated) == 1
    output = capsys.readouterr().out
    assert "Triagem (test:x) × v1 (holdout)" in output
    assert "✕ BLOQUEAR" in output and "10 chamadas" in output
    assert client.get(f"{LAB}/tests").json()[0]["method"] == "agent"

    assert main(["--agent", "triagem", "--dataset", "v1", "--split", "dev"], isolated) == 0
    assert main(["--agent", "outro", "--dataset", "v1"], isolated) == 2
    assert main(["--agent", "triagem", "--dataset", "v9"], isolated) == 2
