"""Testes dos agentes por tarefa: prompt, formato da resposta, juiz, API e testes em lote."""

from __future__ import annotations

import json
import threading
import time
from typing import Any

import pytest

from tests.fakes import ScriptedProvider, first_option, solve
from verificador.api.lab import EXAMPLES
from verificador.golden.genai import ERROR, KINDS, Output, parse_items, plain_answer
from verificador.golden.lab import LabDraft, LabSplit, LabVote
from verificador.providers import ProviderError, Request
from verificador.task_agents import (
    AgentConfig,
    AgentContext,
    AgentStore,
    build_prompt,
    prompting,
)

LAB = "/api/golden-lab"


def _draft(kind: str) -> dict:
    return json.loads((EXAMPLES / f"{kind}.json").read_text(encoding="utf-8"))


def _agent(kind: str, **changes: Any) -> AgentConfig:
    values = {"name": "Teste", "kind": kind, "model": "test:x", "instructions": "INSTRUÇÕES"}
    return AgentConfig(**(values | changes))


def _context(kind: str) -> AgentContext:
    return AgentContext.of(LabDraft.model_validate(_draft(kind)))


def _reply(kind: str, vote: LabVote) -> dict[str, Any]:
    """Resposta perfeita de um modelo, no schema do tipo."""
    draft = LabDraft.model_validate(_draft(kind))
    spec = draft.task.spec()
    items = parse_items(vote.answer or "") if spec.takes_answer(vote.label) else []
    kept = [i.options[0] for i in items if not i.mark]
    pairs = [item.partition("=") for item in kept]
    body: dict[str, Any] = {"justification": "porque sim", "label": vote.label}
    if spec.scorer == "checklist":
        body["answer"] = ". ".join(kept)
        if draft.corpus:
            body["sources"] = [i.options[0] for i in items if i.mark == "@"]
    elif kind == "entities":
        body["entities"] = [{"type": a, "text": b} for a, _, b in pairs]
    elif kind == "extraction":
        body["fields"] = [{"name": a, "value": b} for a, _, b in pairs]
    elif kind == "tools":
        body["tools"] = [c.strip() for item in kept for c in item.split(">")]
    elif name := {"multilabel": "labels", "retrieval": "documents"}.get(kind):
        body[name] = kept
    return body


def _oracle(kind: str) -> ScriptedProvider:
    """Modelo que acerta todos os casos do exemplo (o revisor A é a referência)."""
    cases = LabDraft.model_validate(_draft(kind)).cases

    def reply(request: Request, _: dict) -> dict:
        prompt = request.parts[0].text  # type: ignore[union-attr]
        case = prompt[prompt.index("<caso>") :]
        found = [c for c in cases if f">\n{c.text}\n<" in case and (c.context or "") in case]
        vote = max(found, key=lambda c: len(c.text) + len(c.context or "")).votes[0]
        assert vote is not None
        return _reply(kind, vote)

    return ScriptedProvider(reply)


# -- Prompt ------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_prompt_carries_the_task_but_never_a_tested_reference(kind: str) -> None:
    draft = LabDraft.model_validate(_draft(kind))
    context = AgentContext.of(draft)
    case = next(c for c in draft.cases if c.split is LabSplit.HOLDOUT)
    prompt = build_prompt(_agent(kind, examples=10), context, case.text, case.context or "")

    assert prompt.system.startswith("INSTRUÇÕES")
    assert all(name in prompt.system for name in draft.task.labels)
    assert all(document.id in prompt.system for document in draft.corpus)
    assert draft.task.rubric not in prompt.system
    assert case.text in prompt.user
    for other in draft.cases:
        shown = f">\n{other.text}\n<" in prompt.user
        assert shown is (other is case or other.split is LabSplit.MEMORY), other.id
    assert case.evidence not in prompt.system + prompt.user


def test_rubric_and_examples_are_choices_of_the_agent() -> None:
    context = _context("classification")
    prompt = build_prompt(
        _agent("classification", examples=0, use_rubric=True), context, "Saiu fumaça", ""
    )
    assert context.rubric in prompt.system and "<exemplo>" not in prompt.user
    one = build_prompt(_agent("classification", examples=1), context, "A tomada deu choque", "")
    assert one.user.count("<exemplo>") == 1 and "MSG" not in one.user
    assert "tomada do aparelho" in one.user  # o mais parecido


def test_a_memory_case_is_not_its_own_example() -> None:
    context = _context("classification")
    text = context.examples[0].text
    prompt = build_prompt(_agent("classification", examples=10), context, text, "")
    assert prompt.user.count(text) == 1


def test_large_corpus_goes_by_similarity(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(prompting, "MAX_CORPUS_CHARS", 10)
    monkeypatch.setattr(prompting, "CORPUS_TOP", 1)
    draft = LabDraft.model_validate(_draft("retrieval"))
    prompt = build_prompt(_agent("retrieval"), AgentContext.of(draft), draft.corpus[0].text, "")
    assert draft.corpus[0].text not in prompt.system
    assert f"[{draft.corpus[0].id}]" in prompt.user
    assert f"[{draft.corpus[1].id}]" not in prompt.user


def test_agent_and_dataset_must_be_of_the_same_kind() -> None:
    with pytest.raises(ValueError, match="mesmo tipo"):
        build_prompt(_agent("rag"), _context("chatbot"), "x", "")


# -- Formato da resposta -------------------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_perfect_reply_becomes_the_reference(kind: str) -> None:
    draft = LabDraft.model_validate(_draft(kind))
    spec, context = draft.task.spec(), AgentContext.of(draft)
    for case in draft.cases:
        vote = case.votes[0]
        assert vote is not None
        prompt = build_prompt(_agent(kind), context, case.text, case.context or "")
        output = prompt.convert(prompt.schema.model_validate(_reply(kind, vote)))
        assert (output.label, output.detail) == (vote.label, "porque sim")
        if spec.scorer != "checklist" and spec.takes_answer(vote.label):
            assert output.answer == plain_answer(spec, vote.answer or "")


def _convert(kind: str, **reply: Any) -> Output:
    prompt = build_prompt(_agent(kind), _context(kind), "x", "")
    return prompt.convert(prompt.schema.model_validate({"justification": "", **reply}))


def test_label_follows_the_content() -> None:
    listed = _convert("multilabel", label="SEM_RÓTULO", labels=["PREÇO"])
    assert (listed.label, listed.answer) == ("COM_RÓTULO", "PREÇO")
    assert _convert("multilabel", label="COM_RÓTULO", labels=[]).label == "SEM_RÓTULO"
    assert _convert("multilabel", label="AMBÍGUA", labels=[]).label == "AMBÍGUA"


def test_values_cannot_break_the_reference_syntax() -> None:
    entity = {"type": "PESSOA", "text": "Ana | Bia ~ Lia"}
    assert _convert("entities", label="COM_ENTIDADES", entities=[entity]).answer == (
        "PESSOA=Ana / Bia - Lia"
    )


def test_unknown_options_are_rejected_by_the_schema() -> None:
    with pytest.raises(ValueError):
        _convert("classification", label="OUTRA")
    with pytest.raises(ValueError):
        _convert("multilabel", label="COM_RÓTULO", labels=["INVENTADO"])


# -- Agentes salvos ------------------------------------------------------------------------


def test_agents_are_created_edited_and_removed(client: Any) -> None:
    body = {
        "name": " Triagem ",
        "kind": "classification",
        "model": "test:x",
        "instructions": "Classifique",
    }
    agent = client.post("/api/agents", json=body).json()
    assert agent["name"] == "Triagem" and agent["id"] and agent["updated_at"]
    url = f"/api/agents/{agent['id']}"
    edited = client.put(url, json={**agent, "examples": 0}).json()
    assert (edited["id"], edited["examples"]) == (agent["id"], 0)
    assert client.get("/api/agents").json() == [edited]
    assert client.delete(url).json() == {"deleted": True}
    assert client.get("/api/agents").json() == []
    assert client.put(url, json=agent).status_code == 404
    assert client.delete("/api/agents/..%2Fx").status_code in (404, 405)


@pytest.mark.parametrize(
    "change", [{"kind": "nada"}, {"name": " "}, {"instructions": ""}, {"examples": 11}]
)
def test_invalid_agent_is_rejected(client: Any, change: dict) -> None:
    body = _agent("classification").model_dump(mode="json") | change
    assert client.post("/api/agents", json=body).status_code == 422


def test_store_finds_by_name_or_id(isolated: Any) -> None:
    store = AgentStore(isolated.paths.agents_dir)
    saved = store.save(_agent("rag", name="Suporte"))
    assert store.find("suporte") == store.find(saved.id) == saved
    store.save(_agent("rag", name="Suporte"))
    with pytest.raises(KeyError, match="use o ID"):
        store.find("Suporte")


# -- Experimentar --------------------------------------------------------------------------


def test_try_answers_one_case_with_usage(client: Any, llm: ScriptedProvider) -> None:
    llm.reply = lambda *_: {"justification": "cita fumaça", "label": "URGENTE"}
    body = {"agent": _agent("classification").model_dump(mode="json"), "text": "Saiu fumaça"}
    reply = client.post("/api/agents/try", json=body).json()
    assert (reply["label"], reply["detail"]) == ("URGENTE", "cita fumaça")
    assert (reply["usage"]["calls"], reply["usage"]["input_tokens"]) == (1, 100)
    assert reply["usage"]["cost_usd"] is None  # modelo de teste sem preço

    preview = client.post("/api/agents/preview", json=body).json()
    assert preview["user"] == llm.requests[0].parts[0].text  # type: ignore[union-attr]
    assert preview["system"] == llm.requests[0].system
    assert len(llm.requests) == 1  # a prévia não chama o modelo


def test_try_uses_the_draft_in_the_browser(client: Any, llm: ScriptedProvider) -> None:
    task = {"kind": "classification", "labels": {"FRUTA": "", "PEDRA": ""}}
    body = {
        "agent": _agent("classification").model_dump(mode="json"),
        "draft": {"task": task},
        "text": "maçã",
    }
    assert client.post("/api/agents/try", json=body).json()["label"] == "FRUTA"
    body["version"] = "v9"
    assert client.post("/api/agents/try", json=body).status_code == 404


def test_missing_credentials_and_provider_failures_are_explained(
    client: Any, llm: ScriptedProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    agent = _agent("classification", model="openai:gpt").model_dump(mode="json")
    response = client.post("/api/agents/try", json={"agent": agent, "text": "x"})
    assert response.status_code == 422 and "OPENAI_API_KEY" in response.json()["detail"]

    def fail(*_: Any) -> dict:
        raise ProviderError("sem rede")

    llm.reply = fail
    agent["model"] = "test:x"
    response = client.post("/api/agents/try", json={"agent": agent, "text": "x"})
    assert response.status_code == 502 and "sem rede" in response.json()["detail"]


# -- Teste contra a versão -------------------------------------------------------------------


def _freeze(client: Any, kind: str) -> dict:
    draft = _draft(kind)
    sample = client.post(f"{LAB}/audit", json=draft).json()["audit_sample"]
    response = client.post(f"{LAB}/versions", json=solve(draft, sample))
    assert response.status_code == 200, response.text
    return response.json()


def _save(client: Any, kind: str, **changes: Any) -> str:
    body = _agent(kind, **changes).model_dump(mode="json")
    return client.post("/api/agents", json=body).json()["id"]


def _wait(client: Any, job: dict) -> dict:
    for _ in range(400):
        job = client.get(f"{LAB}/jobs/{job['job_id']}").json()
        if job["status"] != "running":
            return job
        time.sleep(0.02)
    raise AssertionError("o teste não terminou")


@pytest.mark.parametrize("kind", KINDS)
def test_agent_is_measured_against_every_kind(
    client: Any, llm: ScriptedProvider, kind: str
) -> None:
    version = _freeze(client, kind)
    llm.reply = _oracle(kind).reply
    agent_id = _save(client, kind)
    response = client.post(f"{LAB}/versions/v1/agent-tests", json={"agent_id": agent_id})
    assert response.status_code == 200, response.text
    job = _wait(client, response.json())
    assert job["status"] == "done", job["error"]
    report = job["report"]

    held = [c for c in version["cases"] if c["split"] == "holdout"]
    assert job["done"] == len(held) == len(llm.requests)
    assert [i["notes"] for i in report["items"] if i["ok"] is False] == []
    assert [i["ok"] for i in job["items"]] == [i["ok"] for i in report["items"]]
    assert (report["critical_errors"], report["technical_errors"]) == (0, 0)
    assert report["method"] == "agent" and report["agent"]["id"] == agent_id
    assert report["usage"]["calls"] == len(held)
    # O modelo não viu a evidência nem o voto de nenhum caso do holdout.
    seen = "".join(r.system + r.parts[0].text for r in llm.requests)  # type: ignore[union-attr]
    assert not any(c["evidence"] in seen for c in held)
    assert client.get(f"{LAB}/versions/v1").json()["tests"][0] == report


def test_job_validates_before_starting(client: Any, llm: ScriptedProvider) -> None:
    assert client.get(f"{LAB}/jobs/latest").json() == {"status": "none"}
    assert client.get(f"{LAB}/jobs/nada").status_code == 404
    _freeze(client, "classification")
    url = f"{LAB}/versions/v1/agent-tests"
    assert client.post(url, json={"agent_id": "0" * 12}).status_code == 404
    other = client.post(url, json={"agent_id": _save(client, "rag")})
    assert other.status_code == 422 and "mesmo tipo" in other.json()["detail"]
    memory = {"agent_id": _save(client, "classification"), "split": "memory"}
    assert client.post(url, json=memory).status_code == 422
    assert llm.requests == []


def test_failures_are_technical_errors_of_their_own_case(
    client: Any, llm: ScriptedProvider
) -> None:
    _freeze(client, "classification")

    def reply(request: Request, schema: dict) -> dict:
        if "boleto" in request.parts[0].text.split("<caso>")[1]:  # type: ignore[union-attr]
            raise ProviderError("tempo esgotado")
        return first_option(request, schema)

    llm.reply = reply
    body = {"agent_id": _save(client, "classification")}
    job = _wait(client, client.post(f"{LAB}/versions/v1/agent-tests", json=body).json())
    assert job["report"]["technical_errors"] == 1
    failed = next(i for i in job["items"] if i["label"] == ERROR)
    assert failed["id"] == "MSG-005" and "tempo esgotado" in failed["error"]


def test_one_test_at_a_time_and_it_can_be_stopped(client: Any, llm: ScriptedProvider) -> None:
    _freeze(client, "classification")
    release = threading.Event()

    def slow(request: Request, schema: dict) -> dict:
        release.wait(5)
        return first_option(request, schema)

    llm.reply = slow
    url, body = f"{LAB}/versions/v1/agent-tests", {"agent_id": _save(client, "classification")}
    job = client.post(url, json=body).json()
    assert client.post(url, json=body).status_code == 409
    client.post(f"{LAB}/jobs/{job['job_id']}/cancel")
    release.set()
    job = _wait(client, job)
    assert job["status"] == "cancelled" and job["report"] is None
    assert job["done"] < job["total"]
    assert client.get(f"{LAB}/jobs/latest").json()["job_id"] == job["job_id"]
    assert client.get(f"{LAB}/tests").json() == []  # resultado parcial não vira relatório


def test_judge_reads_the_reference_and_decides_the_content(
    client: Any, llm: ScriptedProvider
) -> None:
    _freeze(client, "summary")
    judged: list[str] = []

    def reply(request: Request, _: dict) -> dict:
        if request.task == "golden_judge":
            judged.append(request.parts[0].text)  # type: ignore[union-attr]
            return {"reason": "mesmo sentido", "approved": True}
        return {"justification": "li tudo", "label": "RESUMIR", "answer": "Outras palavras."}

    llm.reply = reply
    body = {"agent_id": _save(client, "summary"), "judge_model": "test:juiz"}
    url = f"{LAB}/versions/v1/agent-tests"
    report = _wait(client, client.post(url, json=body).json())["report"]
    answered = [i for i in report["items"] if i["expected"]["label"] == "RESUMIR"]
    assert all(i["ok"] and "mesmo sentido" in i["detail"] for i in answered)
    assert len(judged) == len(answered)  # decisão errada e abstenção não vão ao juiz
    assert all("<exigido>" in text and "<resposta>" in text for text in judged)
    assert report["judge_model"] == "test:juiz"
    assert report["usage"]["calls"] == len(report["items"]) + len(judged)

    # Sem o juiz, a conferência por texto reprova as mesmas respostas.
    del body["judge_model"]
    report = _wait(client, client.post(url, json=body).json())["report"]
    assert not any(i["ok"] for i in report["items"] if i["expected"]["label"] == "RESUMIR")
