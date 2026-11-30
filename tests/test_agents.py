"""Testes dos agentes mockados, dos contratos e da configuração."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from verificador.agents import (
    AgentFactory,
    LpuAgent,
    MatchAgent,
    MaterialBancoAgent,
    NlpuPricingAgent,
    PromptBuilder,
)
from verificador.config import AppSettings, PromptTemplateSettings, load_settings
from verificador.models.schemas import AgentResponse, BudgetItem, CandidateType, MatchStatus


def _item(name: str, unit: str | None = "UN") -> BudgetItem:
    return BudgetItem(item_id="X", item_name=name, unit=unit)


class TestMockAgents:
    """Comportamento de cada mock isoladamente."""

    def test_material_banco_returns_configured_candidate(self, factory: AgentFactory) -> None:
        """(1) Material Banco encontra o item configurado na sua base."""
        agent = factory.create("material_banco")
        response = agent.match(_item('Rack 19" 44U para sala online'))

        assert isinstance(agent, MaterialBancoAgent)
        assert response.status is MatchStatus.FOUND
        assert response.candidate_type is CandidateType.MATERIAL_BANCO
        assert response.candidate == 'Rack padrão 19" 44U'
        assert 0.0 <= response.score <= 1.0
        assert response.justification.startswith("[MOCK]")

    @pytest.mark.parametrize(
        ("agent_name", "agent_cls", "item_name", "unit", "expected"),
        [
            ("nlpu_pricing", NlpuPricingAgent, "Tomada 2P+T 20A", "UN", "Tomada 2P+T 20A"),
            ("lpu", LpuAgent, "Parede removível", "M²", "Parede drywall"),
            ("lpu", LpuAgent, "Cabo UTP cat. 6", "M", "Cabo de rede UTP cat. 6"),
        ],
    )
    def test_other_agents_find_their_items(
        self,
        factory: AgentFactory,
        agent_name: str,
        agent_cls: type,
        item_name: str,
        unit: str,
        expected: str,
    ) -> None:
        agent = factory.create(agent_name)
        response = agent.match(_item(item_name, unit))
        assert isinstance(agent, agent_cls)
        assert response.status is MatchStatus.FOUND
        assert response.candidate == expected

    def test_not_found_has_no_candidate_nor_score(self, factory: AgentFactory) -> None:
        response = factory.create("material_banco").match(_item("Cabo UTP cat. 6", "M"))
        assert response.status is MatchStatus.NOT_FOUND
        assert response.candidate is None
        assert response.score is None
        assert response.candidate_type is None

    def test_do_not_confuse_rule_discards_candidate(self, factory: AgentFactory) -> None:
        response = factory.create("lpu").match(_item("Compra de plataforma elevatória"))
        assert response.status is MatchStatus.NOT_FOUND
        assert "não confundir com" in response.justification

    def test_dimension_sensitive_rule_discards_candidate(self, factory: AgentFactory) -> None:
        response = factory.create("material_banco").match(_item('Rack 19" 42U'))
        assert response.status is MatchStatus.NOT_FOUND
        assert "sensível à dimensão" in response.justification

    def test_incompatible_unit_discards_candidate(self, factory: AgentFactory) -> None:
        response = factory.create("lpu").match(_item("Cabo UTP cat. 6", "UN"))
        assert response.status is MatchStatus.NOT_FOUND

    def test_threshold_comes_from_settings(self, settings: AppSettings) -> None:
        strict = settings.with_overrides(
            agents={
                "material_banco": {
                    **settings.agents["material_banco"].model_dump(),
                    "threshold": 0.95,
                }
            }
        )
        response = (
            AgentFactory(strict)
            .create("material_banco")
            .match(_item('Rack 19" 44U para sala online'))
        )
        assert response.status is MatchStatus.NOT_FOUND

    def test_mocks_are_deterministic(self, factory: AgentFactory) -> None:
        """(9) Mesma entrada, mesma saída, inclusive entre instâncias diferentes."""
        names = ["Câmera dome IP 4MP", 'Eletroduto PVC 3/4"', "Ponto de lógica", "Taxa extra"]
        first = [
            factory.create(n).match(_item(i)) for n in ("material_banco", "lpu") for i in names
        ]
        second = [
            factory.create(n).match(_item(i)) for n in ("material_banco", "lpu") for i in names
        ]
        assert first == second

    def test_agents_satisfy_protocol(self, factory: AgentFactory) -> None:
        assert all(isinstance(agent, MatchAgent) for agent in factory.create_chain())


class TestAgentResponseContract:
    """Regras do contrato de resposta."""

    def test_found_requires_candidate_and_type(self) -> None:
        with pytest.raises(ValidationError):
            AgentResponse(status=MatchStatus.FOUND, candidate_type=CandidateType.LPU)
        with pytest.raises(ValidationError):
            AgentResponse(status=MatchStatus.FOUND, candidate="x")

    def test_not_found_rejects_candidate_and_score(self) -> None:
        with pytest.raises(ValidationError):
            AgentResponse(status=MatchStatus.NOT_FOUND, candidate="x")
        with pytest.raises(ValidationError):
            AgentResponse(status=MatchStatus.NOT_FOUND, score=0.4)

    def test_score_must_be_between_zero_and_one(self) -> None:
        with pytest.raises(ValidationError):
            AgentResponse.found("x", 1.2, "j", CandidateType.LPU)

    def test_dump_uses_english_contract(self) -> None:
        dumped = AgentResponse.found("x", 0.8, "j", CandidateType.LPU, "LPU-1").model_dump(
            mode="json", exclude={"trace"}
        )
        assert dumped == {
            "candidate": "x",
            "candidate_code": "LPU-1",
            "score": 0.8,
            "justification": "j",
            "candidate_type": "LPU",
            "status": "FOUND",
        }


class TestSettingsAndFactory:
    """Configuração via Dynaconf/TOML e montagem dos agentes."""

    def test_default_order(self, settings: AppSettings) -> None:
        assert settings.orchestrator.agent_order == ("material_banco", "nlpu_pricing", "lpu")

    def test_env_var_overrides_toml(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("VERIFICADOR_AGENTS__LPU__THRESHOLD", "0.9")
        assert load_settings(env="test").agents["lpu"].threshold == 0.9

    def test_env_var_replaces_agent_order(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Listas vindas de variável de ambiente substituem a do TOML (não concatenam)."""
        monkeypatch.setenv("VERIFICADOR_ORCHESTRATOR__AGENT_ORDER", '["lpu", "material_banco"]')
        assert load_settings(env="test").orchestrator.agent_order == ("lpu", "material_banco")

    def test_environment_merges_with_default(self, settings: AppSettings) -> None:
        """[test.logging] muda o nível sem apagar o restante da seção."""
        assert settings.logging.level == "WARNING"
        assert settings.agents["lpu"].threshold == 0.65

    def test_order_with_unknown_agent_is_rejected(self, settings: AppSettings) -> None:
        with pytest.raises(ValidationError):
            settings.with_overrides(orchestrator={"agent_order": ("material_banco", "xpto")})

    def test_invalid_weights_are_rejected(self, settings: AppSettings) -> None:
        with pytest.raises(ValidationError):
            settings.with_overrides(matching={"dice_weight": 0.9, "coverage_weight": 0.9})

    def test_factory_rejects_unknown_agent(self, factory: AgentFactory) -> None:
        with pytest.raises(ValueError, match="desconhecido"):
            factory.create("xpto")


class TestPrompts:
    """Prompts em pt-BR montados a partir do prompts.toml."""

    @pytest.mark.parametrize("agent_name", ["material_banco", "nlpu_pricing", "lpu"])
    def test_prompt_is_rendered_with_item_and_contract(
        self, factory: AgentFactory, agent_name: str
    ) -> None:
        agent = factory.create(agent_name)
        prompt = agent.build_prompt(_item("Parede removível", "M²"))

        assert "Você é o agente" in prompt.system
        assert "Descrição: Parede removível" in prompt.user
        assert "Unidade: M²" in prompt.user
        for key in ("candidate_code", "score", "justification", "status"):
            assert f'"{key}"' in prompt.user
        assert "{" not in prompt.system  # nenhuma variável ficou sem preencher

    def test_prompt_lists_retrieved_candidates(self, factory: AgentFactory) -> None:
        """O prompt leva os candidatos recuperados da KB com os campos de enriquecimento."""
        prompt = factory.create("lpu").build_prompt(_item("Parede removível", "M²"))
        assert "code=LPU-0201 | Parede drywall" in prompt.user
        assert "sinônimos: parede removível" in prompt.user
        assert "não confundir com:" in prompt.user

    def test_missing_unit_is_explicit(self, factory: AgentFactory) -> None:
        prompt = factory.create("lpu").build_prompt(_item("Parede removível", None))
        assert "Unidade: não informada" in prompt.user

    def test_unknown_placeholder_fails_fast(self, settings: AppSettings) -> None:
        template = PromptTemplateSettings(system="Olá {agente}", user="{item_name}")
        with pytest.raises(ValueError, match="desconhecidas"):
            PromptBuilder(template, settings.prompts.response_format)

    def test_every_agent_in_order_needs_a_prompt(self, settings: AppSettings) -> None:
        data = settings.model_dump()
        del data["prompts"]["agents"]["lpu"]
        with pytest.raises(ValidationError, match=r"prompts\.agents"):
            AppSettings.model_validate(data)
