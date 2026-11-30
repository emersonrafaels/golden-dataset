"""Cliente de LLM do Verificador: escolhe o provedor, aplica cache em disco e contingência.

Os agentes de match montam a requisição neutra (`providers.Request`) e chamam
`LlmClient.generate`; trocar de provedor é mudar a string "provedor:modelo" no TOML
(anthropic, openai, google, iara ou stackspot).
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Generic

from pydantic import BaseModel

from verificador import providers
from verificador.config import LlmSettings
from verificador.observability import event
from verificador.providers import ProviderError, Request, TextPart, Usage
from verificador.providers.base import T


@dataclass(frozen=True)
class LlmResult(Generic[T]):
    """Resposta de uma chamada ao LLM, já validada no schema.

    Attributes:
        obj: Objeto validado pelo Pydantic.
        model: "provedor:modelo" pedido na chamada.
        resolved_model: Id que o provedor diz ter usado (snapshot), para auditoria.
        usage: Tokens consumidos (zerados quando veio do cache).
        cached: True se a resposta veio do cache em disco.
        latency_ms: Tempo da chamada (ou da leitura do cache).
    """

    obj: T
    model: str
    resolved_model: str
    usage: Usage
    cached: bool
    latency_ms: float


class DiskCache:
    """Cache de respostas em JSON, por chave da requisição (provedor, modelo, prompt e schema)."""

    def __init__(self, directory: Path) -> None:
        """Guarda o diretório do cache (criado na primeira gravação).

        Args:
            directory: Pasta onde os JSONs ficam.
        """
        self._dir = directory
        self._lock = threading.Lock()

    def _path(self, task: str, provider: str, key: str) -> Path:
        """Arquivo de uma entrada do cache.

        Args:
            task: Tarefa da requisição (prefixo do nome).
            provider: Nome do provedor.
            key: Hash da requisição.

        Returns:
            Caminho do JSON.
        """
        return self._dir / f"{task}_{provider}_{key[:24]}.json"

    def get(self, task: str, provider: str, key: str, output: type[T]) -> tuple[T, str] | None:
        """Resposta guardada para a requisição, se houver e ainda for válida no schema.

        Args:
            task: Tarefa da requisição.
            provider: Nome do provedor.
            key: Hash da requisição.
            output: Schema esperado.

        Returns:
            (objeto validado, modelo resolvido) ou None.
        """
        path = self._path(task, provider, key)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return output.model_validate(data["obj"]), str(data.get("resolved_model", ""))
        except (ValueError, KeyError):
            return None  # entrada corrompida ou de schema antigo: refaz a chamada

    def put(self, task: str, provider: str, key: str, obj: BaseModel, resolved_model: str) -> None:
        """Grava a resposta validada.

        Args:
            task: Tarefa da requisição.
            provider: Nome do provedor.
            key: Hash da requisição.
            obj: Objeto validado.
            resolved_model: Id efetivo do modelo.
        """
        with self._lock:
            self._dir.mkdir(parents=True, exist_ok=True)
            payload = {"obj": obj.model_dump(mode="json"), "resolved_model": resolved_model}
            self._path(task, provider, key).write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )


class LlmClient:
    """Chama o provedor certo para cada "provedor:modelo", com cache e contingência."""

    def __init__(self, settings: LlmSettings) -> None:
        """Guarda a configuração e prepara o cache.

        Args:
            settings: Seção `[llm]` da configuração.
        """
        self._settings = settings
        self._cache = DiskCache(settings.cache_dir) if settings.use_disk_cache else None

    def provider(self, model: str) -> tuple[providers.Provider, str, str]:
        """Instância do provedor e id do modelo para uma string "provedor:modelo".

        Args:
            model: "provedor:modelo" (ou só o id, que usa `default_provider`).

        Returns:
            (provedor, nome do provedor, id do modelo no provedor).

        Raises:
            KeyError: Provedor não registrado.
        """
        name, model_id = providers.split_model(model, self._settings.default_provider)
        instance = providers.get(
            name,
            timeout_s=self._settings.timeout_s,
            max_retries=self._settings.max_retries,
            **self._settings.provider_options.get(name, {}),
        )
        return instance, name, model_id

    def generate(
        self, *, task: str, system: str, user: str, model: str, output: type[T]
    ) -> LlmResult[T]:
        """Uma chamada com saída estruturada; usa o cache e, em erro transitório, a contingência.

        Args:
            task: Nome da tarefa (logs, cache e auditoria), ex.: "match_lpu".
            system: Prompt de sistema.
            user: Mensagem do usuário.
            model: "provedor:modelo".
            output: Schema Pydantic da resposta.

        Returns:
            Resposta validada, modelo usado, tokens e se veio do cache.

        Raises:
            ProviderError: Falha do provedor (e da contingência, se configurada).
        """
        try:
            return self._call(task, system, user, model, output)
        except ProviderError as error:
            fallback = self._settings.fallback_model
            if not (error.transient and fallback and fallback != model):
                raise
            event("llm_fallback", logging.WARNING, task=task, model=model, fallback=fallback)
            return self._call(task, system, user, fallback, output)

    def _call(self, task: str, system: str, user: str, model: str, output: type[T]) -> LlmResult[T]:
        """Executa a chamada num modelo, consultando o cache antes.

        Args:
            task: Nome da tarefa.
            system: Prompt de sistema.
            user: Mensagem do usuário.
            model: "provedor:modelo".
            output: Schema Pydantic da resposta.

        Returns:
            Resposta validada.

        Raises:
            ProviderError: Falha do provedor.
        """
        provider, name, model_id = self.provider(model)
        request = Request(
            task=task,
            system=system,
            parts=[TextPart(user)],
            model=model_id,
            max_tokens=self._settings.max_tokens,
            effort=self._settings.effort,
            timeout_s=self._settings.timeout_s,
        )
        key = request.key(output, name)
        start = time.perf_counter()
        if self._cache and (hit := self._cache.get(task, name, key, output)):
            obj, resolved = hit
            event("llm_cache_hit", logging.DEBUG, task=task, model=model)
            return LlmResult(obj, model, resolved, Usage(), True, _ms(start))

        response = provider.generate(request, output)
        if self._cache:
            self._cache.put(task, name, key, response.obj, response.resolved_model)
        result = LlmResult(
            response.obj, model, response.resolved_model, response.usage, False, _ms(start)
        )
        event(
            "llm_call",
            logging.DEBUG,
            task=task,
            model=model,
            resolved_model=response.resolved_model,
            input_tokens=response.usage.input,
            output_tokens=response.usage.output,
            latency_ms=round(result.latency_ms, 1),
        )
        return result


def _ms(start: float) -> float:
    """Milissegundos desde `start` (de `time.perf_counter`).

    Args:
        start: Instante inicial.

    Returns:
        Tempo decorrido em milissegundos.
    """
    return (time.perf_counter() - start) * 1000
