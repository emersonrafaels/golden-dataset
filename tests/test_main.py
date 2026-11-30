"""Testes das sobrescritas de execução definidas por variáveis no main.py."""

from __future__ import annotations

from pathlib import Path

from main import RunOverrides
from verificador.config import PROJECT_ROOT, AppSettings


def test_without_overrides_keeps_toml_values(settings: AppSettings) -> None:
    assert RunOverrides().apply(settings) == settings


def test_overrides_replace_paths_and_order(settings: AppSettings, tmp_path: Path) -> None:
    # tmp_path é absoluto em qualquer sistema ("/tmp/saida" não é absoluto no Windows).
    output_dir = tmp_path / "saida"
    overrides = RunOverrides(
        input_csv=Path("data/input/outro.csv"),
        output_dir=output_dir,
        agent_order=("lpu", "material_banco"),
    )
    result = overrides.apply(settings)

    assert result.paths.input_csv == PROJECT_ROOT / "data/input/outro.csv"
    assert result.paths.output_dir == output_dir
    assert result.orchestrator.agent_order == ("lpu", "material_banco")
    assert result.agents == settings.agents


def test_cli_defaults_come_from_module_variables() -> None:
    from main import PANEL_HOST, PANEL_PORT, parse_args

    args = parse_args([])
    assert (args.port, args.host, args.open_panel) == (PANEL_PORT, PANEL_HOST, True)
    assert args.run is False  # abrir o painel não executa o modelo


def test_cli_run_executes_a_new_test() -> None:
    from main import parse_args

    assert parse_args(["--run"]).run is True
    args = parse_args(["-r", "--no-panel"])
    assert (args.run, args.open_panel) == (True, False)


def test_cli_sets_port_host_and_no_panel() -> None:
    from main import parse_args

    args = parse_args(["--port", "8081", "--host", "0.0.0.0", "--no-panel"])
    assert (args.port, args.host, args.open_panel) == (8081, "0.0.0.0", False)
    assert parse_args(["-p", "9000"]).port == 9000


def test_cli_rejects_invalid_port() -> None:
    import pytest

    from main import parse_args

    with pytest.raises(SystemExit):
        parse_args(["--port", "70000"])
