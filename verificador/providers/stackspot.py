"""Provedor StackSpot AI: executa um agente do StackSpot pela Agents API (HTTP).

Documentação: https://ai.stackspot.com/docs/agents/agent-api/agents-api

Diferente dos outros provedores, o "modelo" aqui é o **id do agente** criado no portal
do StackSpot ("stackspot:<agent_id>"): o LLM, o prompt base e as Knowledge Sources
ficam configurados no próprio agente. O provedor:

1. obtém o token por `client_credentials` no IDM do StackSpot
   (`POST https://idm.stackspot.com/{realm}/oidc/oauth/token`) e o reaproveita até
   perto de expirar;
2. chama `POST {inference_url}/v1/agent/{agent_id}/chat` com `user_prompt` (prompt
   de sistema + mensagem + instrução do JSON Schema esperado), sem streaming;
3. lê `message`, extrai e valida o JSON no schema Pydantic (a Agents API não tem
   saída estruturada nativa) e normaliza o uso de `tokens.user/enrichment/output`.

Credenciais no ambiente (ou em config/.secrets.toml): STACKSPOT_CLIENT_ID,
STACKSPOT_CLIENT_SECRET (a "client key" da Service Credential) e STACKSPOT_REALM.
Opções em [default.llm.provider_options.stackspot] (settings.toml): realm, idm_url,
inference_url, stackspot_knowledge, return_ks_in_response, account_id.

Limitações: só texto (imagens e PDFs exigiriam o fluxo de upload, não integrado);
sem lote assíncrono.
"""

from __future__ import annotations

import logging
import os
import random
import threading
import time
from typing import Any

import httpx
from pydantic import ValidationError

from ..observability import event
from .base import (
    Provider,
    ProviderError,
    ProviderResponse,
    Request,
    T,
    TextPart,
    Usage,
)
from .iara import extract_json, parse_output, schema_instructions

DEFAULT_IDM_URL = "https://idm.stackspot.com"
DEFAULT_INFERENCE_URL = "https://genai-inference-app.stackspot.com"
# A documentação não informa a validade do token; sem `expires_in`, renova após 10 min.
DEFAULT_TOKEN_TTL_S = 600
TOKEN_REFRESH_MARGIN_S = 60
TRANSIENT_STATUS = frozenset({408, 409, 425, 429, 500, 502, 503, 504})


class StackSpotProvider(Provider):
    """Agentes do StackSpot AI pela Agents API, com saída JSON validada pelo Pydantic.

    Attributes:
        realm: Realm (conta) do StackSpot usado no IDM.
        stackspot_knowledge: Se True, o agente também consulta a base de conhecimento
            do StackSpot (`stackspot_knowledge` na Agents API).
        return_ks_in_response: Se True, a resposta traz os ids das Knowledge Sources usadas.
    """

    name = "stackspot"

    def __init__(
        self,
        timeout_s: float = 180,
        max_retries: int = 4,
        realm: str = "",
        idm_url: str = DEFAULT_IDM_URL,
        inference_url: str = DEFAULT_INFERENCE_URL,
        stackspot_knowledge: bool = False,
        return_ks_in_response: bool = False,
        account_id: str = "",
        client: httpx.Client | None = None,
    ) -> None:
        """
        Args:
            timeout_s: Limite de cada requisição HTTP, em segundos.
            max_retries: Novas tentativas em erro transitório (429, 5xx, timeout, conexão).
            realm: Realm da conta; vazio usa a variável STACKSPOT_REALM.
            idm_url: Base do servidor de identidade (token).
            inference_url: Base da API de inferência dos agentes.
            stackspot_knowledge: Repassado à Agents API (consulta à base do StackSpot).
            return_ks_in_response: Repassado à Agents API (ids das Knowledge Sources na resposta).
            account_id: Valor do cabeçalho `x-account-id` (contas Enterprise); vazio não envia.
            client: Cliente HTTP pronto (testes); None cria um `httpx.Client`.
        """
        self.realm = realm or os.getenv("STACKSPOT_REALM", "")
        self._idm_url = idm_url.rstrip("/")
        self._inference_url = inference_url.rstrip("/")
        self.stackspot_knowledge = stackspot_knowledge
        self.return_ks_in_response = return_ks_in_response
        self._account_id = account_id or os.getenv("STACKSPOT_ACCOUNT_ID", "")
        self._timeout_s = timeout_s
        self._max_retries = max_retries
        self._http = client or httpx.Client(timeout=timeout_s)
        self._token: str | None = None
        self._token_expires_at = 0.0
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ autenticação
    def _access_token(self, force: bool = False) -> str:
        """Token de acesso do IDM, reaproveitado até perto de expirar.

        Args:
            force: Se True, ignora o token guardado e pede outro (ex.: após um 401).

        Returns:
            O `access_token` vigente.

        Raises:
            ProviderError: Sem credenciais configuradas ou falha no IDM.
        """
        with self._lock:
            if not force and self._token and time.monotonic() < self._token_expires_at:
                return self._token
            client_id = os.getenv("STACKSPOT_CLIENT_ID")
            client_secret = os.getenv("STACKSPOT_CLIENT_SECRET")
            if not (client_id and client_secret and self.realm):
                raise ProviderError(
                    "StackSpot sem credenciais: defina stackspot_client_id, "
                    "stackspot_client_secret e stackspot_realm em config/.secrets.toml "
                    "(ou as variáveis STACKSPOT_*)."
                )
            url = f"{self._idm_url}/{self.realm}/oidc/oauth/token"
            try:
                resp = self._http.post(
                    url,
                    data={
                        "grant_type": "client_credentials",
                        "client_id": client_id,
                        "client_secret": client_secret,
                    },
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                    timeout=self._timeout_s,
                )
            except httpx.HTTPError as e:
                raise ProviderError(f"StackSpot IDM indisponível: {e}", transient=True) from e
            if resp.status_code != 200:
                raise ProviderError(
                    f"StackSpot IDM recusou as credenciais (HTTP {resp.status_code}): "
                    f"{resp.text[:200]}",
                    transient=resp.status_code in TRANSIENT_STATUS,
                )
            body = resp.json()
            token = body.get("access_token")
            if not token:
                raise ProviderError("StackSpot IDM respondeu sem access_token")
            ttl = float(body.get("expires_in") or DEFAULT_TOKEN_TTL_S)
            self._token = token
            self._token_expires_at = time.monotonic() + max(ttl - TOKEN_REFRESH_MARGIN_S, 30)
            return token

    # ------------------------------------------------------------------ chamada
    def _prompt(self, req: Request, output: type[T]) -> str:
        """Junta prompt de sistema, mensagem e instrução de formato num único `user_prompt`.

        A Agents API recebe só o texto do usuário (o prompt base do agente fica no
        portal); por isso as instruções do Verificador vão no começo da mensagem.

        Args:
            req: Requisição neutra.
            output: Schema Pydantic esperado.

        Returns:
            Texto enviado em `user_prompt`.

        Raises:
            ProviderError: Se a requisição tiver imagem ou documento (não suportados).
        """
        texts: list[str] = []
        for part in req.parts:
            if not isinstance(part, TextPart):
                raise ProviderError(
                    f"[{req.task}] o provedor stackspot aceita só texto; imagens e PDFs exigem o "
                    "fluxo de upload da Agents API, ainda não integrado"
                )
            texts.append(part.text)
        sections = [req.system.strip(), *texts]
        return "\n\n".join(s for s in sections if s) + schema_instructions(output)

    def _post_chat(self, agent_id: str, payload: dict[str, Any], task: str) -> dict[str, Any]:
        """POST no endpoint de chat do agente, com retentativa e renovação do token.

        Args:
            agent_id: Id do agente no StackSpot.
            payload: Corpo JSON da Agents API.
            task: Nome da tarefa (para mensagens e logs).

        Returns:
            Corpo JSON da resposta.

        Raises:
            ProviderError: Falha definitiva (4xx) ou transitória após esgotar as tentativas.
        """
        url = f"{self._inference_url}/v1/agent/{agent_id}/chat"
        refreshed = False
        attempt = 0
        while True:
            headers = {
                "Authorization": f"Bearer {self._access_token()}",
                "Content-Type": "application/json",
            }
            if self._account_id:
                headers["x-account-id"] = self._account_id
            try:
                resp = self._http.post(url, json=payload, headers=headers, timeout=self._timeout_s)
            except httpx.HTTPError as e:
                error: ProviderError = ProviderError(
                    f"[{task}] StackSpot: {type(e).__name__}: {e}", transient=True
                )
            else:
                if resp.status_code == 200:
                    return resp.json()
                if resp.status_code == 401 and not refreshed:
                    # Token revogado ou expirado antes do previsto: renova uma vez e repete.
                    self._access_token(force=True)
                    refreshed = True
                    continue
                error = ProviderError(
                    f"[{task}] StackSpot respondeu HTTP {resp.status_code}: {resp.text[:300]}",
                    transient=resp.status_code in TRANSIENT_STATUS,
                )
            if not error.transient or attempt >= self._max_retries:
                raise error
            attempt += 1
            delay = min(2**attempt + random.uniform(0, 1), 30)
            event(
                "stackspot_retry",
                logging.WARNING,
                task=task,
                attempt=attempt,
                delay_s=round(delay, 1),
                error=str(error)[:200],
            )
            time.sleep(delay)

    def generate(self, req: Request, output: type[T]) -> ProviderResponse[T]:
        """Executa o agente do StackSpot e valida a resposta no schema.

        Args:
            req: Requisição neutra; `req.model` é o id do agente no StackSpot.
            output: Modelo Pydantic que a resposta precisa seguir.

        Returns:
            Objeto validado, uso de tokens e o agente usado.

        Raises:
            ProviderError: Falha da API, resposta truncada ou fora do schema.
        """
        payload: dict[str, Any] = {
            "streaming": False,
            "user_prompt": self._prompt(req, output),
            "stackspot_knowledge": self.stackspot_knowledge,
            "return_ks_in_response": self.return_ks_in_response,
        }
        body = self._post_chat(req.model, payload, req.task)
        stop_reason = str(body.get("stop_reason") or "")
        if stop_reason in ("length", "max_tokens"):
            raise ProviderError(
                f"[{req.task}] resposta do StackSpot cortada (stop_reason={stop_reason})",
                truncated=True,
            )
        text = str(body.get("message") or "")
        try:
            obj, repairs = parse_output(extract_json(text), output)
        except (ValidationError, ValueError) as e:
            preview = " ".join(text.split())[:200]
            raise ProviderError(
                f"[{req.task}] resposta do StackSpot fora do formato esperado: {e}; "
                f"início: {preview!r}"
            ) from e
        if repairs:
            event("stackspot_output_repaired", task=req.task, repairs=repairs)
        tokens = body.get("tokens") or {}
        return ProviderResponse(
            obj=obj,
            usage=Usage(
                # "enrichment" são os tokens da busca nas Knowledge Sources: entram como entrada.
                input=int(tokens.get("user") or 0) + int(tokens.get("enrichment") or 0),
                output=int(tokens.get("output") or 0),
            ),
            resolved_model=f"stackspot-agent:{req.model}",
            response_id=str(body.get("conversation_id") or ""),
        )
