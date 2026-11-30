"""Testes do decisor por LLM, do cliente com cache e do provedor StackSpot (sem rede)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from verificador import providers
from verificador.agents import AgentFactory, LlmDecider, MatchDecision
from verificador.config import AppSettings, LlmSettings
from verificador.llm import LlmClient
from verificador.models.schemas import BudgetItem, MatchStatus
from verificador.providers import Provider, ProviderError, ProviderResponse, Request, Usage
from verificador.providers.stackspot import StackSpotProvider


class FakeProvider(Provider):
    """Provedor que devolve decisões pré-programadas e conta as chamadas."""

    name = "fake"

    def __init__(self, decision: dict, **_: object) -> None:
        self.decision = decision
        self.requests: list[Request] = []

    def generate(self, req: Request, output: type) -> ProviderResponse:
        self.requests.append(req)
        return ProviderResponse(
            obj=output.model_validate(self.decision),
            usage=Usage(input=100, output=20),
            resolved_model=f"fake-{req.model}",
        )


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch):
    """Registra o provedor falso e devolve uma função que o configura."""

    def install(decision: dict) -> FakeProvider:
        provider = FakeProvider(decision)
        providers.set_instance("fake", provider)
        return provider

    monkeypatch.setitem(providers.PROVIDERS, "fake", lambda **kw: FakeProvider({}, **kw))
    yield install
    providers.clear_instances()


def _agent(settings: AppSettings, tmp_path: Path, name: str = "lpu"):
    """Agente com o provedor falso ("fake:modelo-x")."""
    api = settings.with_overrides(llm={"model": "fake:modelo-x", "cache_dir": tmp_path / "cache"})
    agent = AgentFactory(api, LlmClient(api.llm)).create(name)
    assert isinstance(agent.decider, LlmDecider)
    return agent


ITEM = BudgetItem(item_id="X", item_name="Parede removível", unit="M²")


class TestLlmDecider:
    def test_found_uses_retrieved_candidate(self, settings, tmp_path, fake) -> None:
        provider = fake(
            {
                "candidate_code": "LPU-0201",
                "score": 0.92,
                "justification": "sinônimo",
                "status": "FOUND",
            }
        )
        response = _agent(settings, tmp_path).match(ITEM)

        assert response.status is MatchStatus.FOUND
        assert response.candidate == "Parede drywall"
        assert response.candidate_code == "LPU-0201"
        assert response.trace.model == "fake:modelo-x"
        assert response.trace.input_tokens == 100
        assert "LPU-0201" in response.trace.retrieved
        assert "code=LPU-0201" in provider.requests[0].parts[0].text

    def test_below_threshold_becomes_not_found(self, settings, tmp_path, fake) -> None:
        fake(
            {
                "candidate_code": "LPU-0201",
                "score": 0.3,
                "justification": "fraco",
                "status": "FOUND",
            }
        )
        response = _agent(settings, tmp_path).match(ITEM)
        assert response.status is MatchStatus.NOT_FOUND
        assert response.trace.raw_score == 0.3
        assert "< limiar" in response.justification

    def test_invented_code_is_a_technical_error(self, settings, tmp_path, fake) -> None:
        fake({"candidate_code": "LPU-9999", "score": 0.9, "justification": "x", "status": "FOUND"})
        with pytest.raises(ProviderError, match="não está entre os candidatos"):
            _agent(settings, tmp_path).match(ITEM)

    def test_not_found_passes_through(self, settings, tmp_path, fake) -> None:
        fake(
            {"candidate_code": None, "score": None, "justification": "nada", "status": "NOT_FOUND"}
        )
        response = _agent(settings, tmp_path).match(ITEM)
        assert response.status is MatchStatus.NOT_FOUND
        assert response.candidate is None and response.score is None


class TestLlmClientCache:
    def test_second_identical_call_comes_from_cache(self, tmp_path, fake) -> None:
        provider = fake(
            {"candidate_code": "A", "score": 0.9, "justification": "j", "status": "FOUND"}
        )
        client = LlmClient(LlmSettings(model="fake:m", cache_dir=tmp_path))
        kwargs = {
            "task": "t",
            "system": "s",
            "user": "u",
            "model": "fake:m",
            "output": MatchDecision,
        }
        first = client.generate(**kwargs)
        second = client.generate(**kwargs)

        assert not first.cached and second.cached
        assert second.obj == first.obj
        assert len(provider.requests) == 1


def _stackspot(handler) -> StackSpotProvider:
    return StackSpotProvider(
        realm="minha-conta",
        max_retries=1,
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )


def _request() -> Request:
    return Request(
        task="match_lpu",
        system="sistema",
        parts=[providers.TextPart("item")],
        model="AGENT-1",
        max_tokens=500,
    )


class TestStackSpotProvider:
    @pytest.fixture(autouse=True)
    def _credentials(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("STACKSPOT_CLIENT_ID", "id")
        monkeypatch.setenv("STACKSPOT_CLIENT_SECRET", "segredo")

    def test_token_then_chat_with_json_in_message(self) -> None:
        calls: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            if request.url.path.endswith("/oidc/oauth/token"):
                assert b"grant_type=client_credentials" in request.content
                return httpx.Response(200, json={"access_token": "tok", "expires_in": 900})
            body = json.loads(request.content)
            assert request.url.path == "/v1/agent/AGENT-1/chat"
            assert request.headers["Authorization"] == "Bearer tok"
            assert body["streaming"] is False and "sistema" in body["user_prompt"]
            message = (
                'Segue:\n```json\n{"candidate_code": "LPU-0201", "score": 0.9, '
                '"justification": "ok", "status": "FOUND"}\n```'
            )
            return httpx.Response(
                200,
                json={
                    "message": message,
                    "stop_reason": "stop",
                    "tokens": {"user": 10, "enrichment": 5, "output": 7},
                },
            )

        response = _stackspot(handler).generate(_request(), MatchDecision)

        assert response.obj.candidate_code == "LPU-0201"
        assert (response.usage.input, response.usage.output) == (15, 7)
        assert response.resolved_model == "stackspot-agent:AGENT-1"
        assert calls[0].url.host == "idm.stackspot.com"
        assert calls[0].url.path == "/minha-conta/oidc/oauth/token"

    def test_refreshes_token_once_on_401(self) -> None:
        tokens = iter(["velho", "novo"])

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/token"):
                return httpx.Response(200, json={"access_token": next(tokens)})
            if request.headers["Authorization"] == "Bearer velho":
                return httpx.Response(401, text="expirado")
            return httpx.Response(
                200,
                json={
                    "message": '{"candidate_code": null, "score": null, "justification": "x", '
                    '"status": "NOT_FOUND"}',
                    "tokens": {},
                },
            )

        response = _stackspot(handler).generate(_request(), MatchDecision)
        assert response.obj.status == "NOT_FOUND"

    def test_client_error_is_not_transient(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/token"):
                return httpx.Response(200, json={"access_token": "tok"})
            return httpx.Response(404, text="agente não encontrado")

        with pytest.raises(ProviderError) as error:
            _stackspot(handler).generate(_request(), MatchDecision)
        assert not error.value.transient

    def test_missing_credentials_is_explicit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("STACKSPOT_CLIENT_ID")
        with pytest.raises(ProviderError, match="sem credenciais"):
            _stackspot(lambda r: httpx.Response(500)).generate(_request(), MatchDecision)
