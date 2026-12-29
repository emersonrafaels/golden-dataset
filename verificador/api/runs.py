"""Testes de agentes em segundo plano, com o progresso caso a caso.

O painel inicia o teste e consulta o andamento enquanto ele roda. Um teste interrompido não
gera relatório: o resultado parcial não decide nada.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

from loguru import logger

RUNNING, DONE, CANCELLED, FAILED = "running", "done", "cancelled", "failed"
PENDING, ANALYZING, FINISHED = "pending", "running", "done"
KEEP_FINISHED = 5  # testes terminados que ficam na memória do servidor


class TestJob:
    """Um teste em andamento; os acessos passam por um lock, porque ele roda em outra thread."""

    __test__ = False  # não é uma classe de teste do pytest

    def __init__(self, title: dict[str, Any], cases: Sequence[tuple[str, str]]) -> None:
        """Monta a fila com todos os casos "na fila".

        Args:
            title: O que está sendo testado (versão, conjunto e agente), devolvido ao painel.
            cases: ID e texto de cada caso.
        """
        self.id = uuid.uuid4().hex
        self.status = RUNNING
        self.started_at = datetime.now(UTC)
        self._title = title
        self._items = {i: {"id": i, "text": text, "state": PENDING} for i, text in cases}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._started = time.perf_counter()
        self._finished: float | None = None
        self._report: dict[str, Any] | None = None
        self._error: str | None = None

    def update(self, case_id: str, **values: Any) -> None:
        """Atualiza um caso da fila.

        Args:
            case_id: ID do caso.
            **values: Estado, resposta e conferência.
        """
        with self._lock:
            self._items[case_id].update(values)

    def cancel(self) -> None:
        """Pede a interrupção: os casos em análise terminam e os seguintes não começam."""
        self._stop.set()

    def should_stop(self) -> bool:
        """True depois do pedido de interrupção."""
        return self._stop.is_set()

    def finish(
        self, status: str, report: dict[str, Any] | None = None, error: str | None = None
    ) -> None:
        """Encerra o teste.

        Args:
            status: DONE, CANCELLED ou FAILED.
            report: Relatório gravado, quando concluído.
            error: Motivo da falha.
        """
        with self._lock:
            self.status, self._report, self._error = status, report, error
            self._finished = time.perf_counter()

    def snapshot(self) -> dict[str, Any]:
        """Estado atual: fila, contagens, tempo e, ao fim, o relatório."""
        with self._lock:
            items = [dict(item) for item in self._items.values()]
            elapsed = ((self._finished or time.perf_counter()) - self._started) * 1000
            done = sum(i["state"] == FINISHED for i in items)
            waiting = self.status == RUNNING and 0 < done < len(items)
            return {
                **self._title,
                "job_id": self.id,
                "status": self.status,
                "started_at": self.started_at.isoformat(),
                "total": len(items),
                "done": done,
                "elapsed_ms": round(elapsed, 1),
                "eta_ms": round(elapsed / done * (len(items) - done), 1) if waiting else None,
                "items": items,
                "error": self._error,
                "report": self._report,
            }


class JobRegistry:
    """O teste em andamento e os últimos terminados."""

    def __init__(self) -> None:
        """Começa sem testes."""
        self._jobs: dict[str, TestJob] = {}
        self._lock = threading.Lock()

    def start(self, job: TestJob, work: Callable[[TestJob], None]) -> TestJob:
        """Registra o teste e o executa numa thread.

        Args:
            job: Teste com a fila montada.
            work: Função que roda o teste e chama `job.finish(...)`.

        Returns:
            O próprio teste.

        Raises:
            RuntimeError: Se já houver um teste em andamento.
        """
        with self._lock:
            if any(j.status == RUNNING for j in self._jobs.values()):
                raise RuntimeError("já há um teste em andamento; aguarde ou interrompa-o")
            for old in list(self._jobs)[: max(0, len(self._jobs) - KEEP_FINISHED + 1)]:
                del self._jobs[old]
            self._jobs[job.id] = job

        def target() -> None:
            try:
                work(job)
            # Captura ampla de propósito: a falha vira estado do teste, não some na thread.
            except Exception as exc:
                logger.opt(exception=True).error("Falha no teste em segundo plano")
                job.finish(FAILED, error=f"{type(exc).__name__}: {exc}")

        threading.Thread(target=target, name=f"teste-{job.id[:8]}", daemon=True).start()
        return job

    def get(self, job_id: str | None = None) -> TestJob:
        """Teste pelo ID, ou o mais recente.

        Args:
            job_id: ID do teste; None devolve o último iniciado.

        Returns:
            Teste.

        Raises:
            KeyError: Se não existir ou já tiver sido descartado.
        """
        with self._lock:
            if job_id is None and self._jobs:
                return list(self._jobs.values())[-1]
            if job_id not in self._jobs:
                raise KeyError(f"teste {job_id} não encontrado" if job_id else "nenhum teste")
            return self._jobs[job_id]
