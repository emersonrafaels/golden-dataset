"""Execuções do lote em segundo plano, com o progresso item a item (fila do painel).

O painel inicia o lote (`POST /api/runs/jobs`) e consulta o andamento
(`GET /api/runs/jobs/{id}`) enquanto ele roda: cada item aparece como "na fila",
"analisando" ou "concluído", já com a classe predita, o candidato e a conferência com
o gabarito. O lote pode ser interrompido; os itens já analisados ficam no resultado,
mas uma execução interrompida não entra no histórico.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from loguru import logger

from verificador.models.schemas import InferenceRecord

# Estados do lote e de cada item da fila.
RUNNING, DONE, CANCELLED, FAILED = "running", "done", "cancelled", "failed"
PENDING, ANALYZING, FINISHED = "pending", "running", "done"

# Quantos lotes terminados ficam guardados na memória do servidor.
KEEP_FINISHED = 5


class BatchJob:
    """Um lote em andamento: fila de itens, progresso, custo parcial e resultado final.

    Implementa o `BatchProgress` do pipeline; todos os acessos passam por um lock,
    porque o lote roda numa thread e o painel lê o estado em outra.
    """

    def __init__(
        self,
        items: list[dict[str, Any]],
        verdict_of: Callable[[Mapping[str, Any]], str],
        cost_of: Callable[[Mapping[str, Any]], dict[str, Any]],
    ) -> None:
        """Monta a fila com todos os itens "na fila".

        Args:
            items: Itens do lote, na ordem (`item_id`, `item_name`, `unit`).
            verdict_of: Confere uma linha de resultado com o gabarito (PASS, FAIL…).
            cost_of: Custo estimado de uma linha de resultado.
        """
        self.id = uuid.uuid4().hex
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._verdict_of = verdict_of
        self._cost_of = cost_of
        self._started = time.perf_counter()
        self._finished: float | None = None
        self.started_at = datetime.now(UTC)
        self.status = RUNNING
        self.error: str | None = None
        self.result: dict[str, Any] | None = None
        self._usd = 0.0
        self._items = [
            {**item, "position": i, "state": PENDING} for i, item in enumerate(items, start=1)
        ]

    # -- BatchProgress (chamado pela thread do lote) -------------------------------------

    def item_started(self, position: int, item_id: str) -> None:
        """Marca o item como "analisando".

        Args:
            position: Posição do item (1 = primeiro).
            item_id: ID do item.
        """
        with self._lock:
            self._items[position - 1]["state"] = ANALYZING

    def item_finished(self, position: int, record: InferenceRecord) -> None:
        """Marca o item como concluído, com a classe predita e a conferência.

        Args:
            position: Posição do item (1 = primeiro).
            record: Registro de saída do item.
        """
        row = record.to_row()
        cost = self._cost_of(row)
        with self._lock:
            self._usd += cost["usd"]
            self._items[position - 1].update(
                state=FINISHED,
                status=record.status.value,
                candidate_type=record.candidate_type.value if record.candidate_type else None,
                candidate=record.candidate,
                score=record.score,
                latency_ms=record.latency_ms,
                input_tokens=record.input_tokens,
                output_tokens=record.output_tokens,
                cost_usd=cost["usd"],
                error_message=record.error_message,
                executed_agents=record.executed_agents,
                verdict=self._verdict_of(row),
            )

    def should_stop(self) -> bool:
        """True depois que o painel pediu para interromper."""
        return self._stop.is_set()

    # -- Controle ------------------------------------------------------------------------

    def cancel(self) -> None:
        """Pede a interrupção: o item em análise termina e os seguintes não começam."""
        self._stop.set()

    def finish(
        self, status: str, result: dict[str, Any] | None = None, error: str | None = None
    ) -> None:
        """Encerra o lote com o estado final.

        Args:
            status: DONE, CANCELLED ou FAILED.
            result: Resultado completo (o mesmo de `PanelService.run_batch`).
            error: Mensagem da falha, quando `status` é FAILED.
        """
        with self._lock:
            self.status = status
            self.result = result
            self.error = error
            self._finished = time.perf_counter()

    @property
    def finished(self) -> bool:
        """O lote já terminou (concluído, interrompido ou com falha)."""
        return self.status != RUNNING

    def snapshot(self) -> dict[str, Any]:
        """Estado atual para o painel: fila, contagens, tempo, estimativa e custo.

        Returns:
            Dicionário serializável em JSON.
        """
        with self._lock:
            items = [dict(item) for item in self._items]
            end = self._finished or time.perf_counter()
            elapsed_ms = (end - self._started) * 1000
            done = sum(item["state"] == FINISHED for item in items)
            remaining = len(items) - done
            eta_ms = (
                elapsed_ms / done * remaining
                if self.status == RUNNING and done and remaining
                else None
            )
            return {
                "job_id": self.id,
                "status": self.status,
                "started_at": self.started_at.isoformat(),
                "total": len(items),
                "done": done,
                "elapsed_ms": round(elapsed_ms, 1),
                "eta_ms": round(eta_ms, 1) if eta_ms is not None else None,
                "cost_usd": round(self._usd, 6),
                "items": items,
                "error": self.error,
                "result": self.result,
            }


class JobRegistry:
    """Lotes conhecidos pelo servidor (o em andamento e os últimos terminados)."""

    def __init__(self) -> None:
        """Começa sem lotes."""
        self._jobs: dict[str, BatchJob] = {}
        self._lock = threading.Lock()

    def start(self, job: BatchJob, work: Callable[[BatchJob], None]) -> BatchJob:
        """Registra o lote e o executa numa thread.

        Args:
            job: Lote com a fila montada.
            work: Função que roda o lote e chama `job.finish(...)`.

        Returns:
            O próprio lote.

        Raises:
            RuntimeError: Se já houver um lote em andamento.
        """
        with self._lock:
            if any(not j.finished for j in self._jobs.values()):
                raise RuntimeError("já há um lote em andamento; aguarde ou interrompa-o")
            finished = [j for j in self._jobs.values() if j.finished]
            for old in finished[: max(0, len(finished) - KEEP_FINISHED + 1)]:
                del self._jobs[old.id]
            self._jobs[job.id] = job

        def target() -> None:
            try:
                work(job)
            # Captura ampla de propósito: a falha vira estado do lote, não some na thread.
            except Exception as exc:
                logger.opt(exception=True).error("Falha no lote em segundo plano")
                job.finish(FAILED, error=f"{type(exc).__name__}: {exc}")

        threading.Thread(target=target, name=f"lote-{job.id[:8]}", daemon=True).start()
        return job

    def get(self, job_id: str) -> BatchJob | None:
        """Lote pelo ID (None se não existir ou já tiver sido descartado)."""
        with self._lock:
            return self._jobs.get(job_id)

    def latest(self) -> BatchJob | None:
        """Lote mais recente (o em andamento, se houver)."""
        with self._lock:
            jobs = list(self._jobs.values())
        running = [j for j in jobs if not j.finished]
        if running:
            return running[-1]
        return max(jobs, key=lambda j: j.started_at, default=None)
