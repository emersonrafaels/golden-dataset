"""Métricas operacionais da execução.

São métricas de operação (volume, cobertura de candidatos, latência e tokens). Não
são acurácia nem precisão: essas vêm da conferência contra o gabarito
(`verificador.golden`).
"""

from __future__ import annotations

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from verificador.models.schemas import CandidateType, MatchStatus


class OperationalMetrics(BaseModel):
    """Resumo operacional de uma execução do pipeline."""

    model_config = ConfigDict(frozen=True)

    total_items: int = Field(ge=0)
    found: int = Field(ge=0)
    not_found: int = Field(ge=0)
    error: int = Field(ge=0)
    candidates_by_type: dict[str, int]
    candidate_found_rate: float = Field(ge=0.0, le=1.0)
    mean_latency_ms: float = Field(ge=0.0)
    p95_latency_ms: float = Field(ge=0.0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)

    def to_report(self) -> str:
        """Texto em pt-BR para o terminal.

        Returns:
            Relatório de várias linhas com contagens, taxa e latências.
        """
        by_type = "\n".join(
            f"    - {name}: {count}" for name, count in self.candidates_by_type.items()
        )
        return (
            "Métricas operacionais (acurácia e precisão vêm da conferência com o gabarito)\n"
            f"  Itens analisados: {self.total_items}\n"
            f"  Com equivalente encontrado: {self.found}\n"
            f"  Sem equivalente: {self.not_found}\n"
            f"  Com erro técnico: {self.error}\n"
            f"  Encontrados por catálogo:\n{by_type}\n"
            f"  Itens com equivalente: {self.candidate_found_rate:.1%}\n"
            f"  Tempo médio por item: {self.mean_latency_ms / 1000:.1f} s\n"
            f"  Tempo por item (95% dos itens até): {self.p95_latency_ms / 1000:.1f} s\n"
            f"  Tokens: {self.input_tokens} de entrada, {self.output_tokens} de saída"
        )


class OperationalMetricsCalculator:
    """Calcula `OperationalMetrics` a partir do DataFrame de saída."""

    STATUS_COLUMN = "status"
    TYPE_COLUMN = "candidate_type"
    LATENCY_COLUMN = "latency_ms"

    def calculate(self, df_results: pd.DataFrame) -> OperationalMetrics:
        """Agrega contagens por status e tipo, taxa de candidatos e latências.

        Args:
            df_results: DataFrame de saída, com as colunas status, candidate_type e
                latency_ms (e, se houver, input_tokens e output_tokens).

        Returns:
            Métricas da execução; com DataFrame vazio, taxas e latências são 0.
        """
        total = len(df_results)
        status_counts = df_results[self.STATUS_COLUMN].value_counts()
        found = int(status_counts.get(MatchStatus.FOUND.value, 0))
        found_rows = df_results[df_results[self.STATUS_COLUMN] == MatchStatus.FOUND.value]
        type_counts = found_rows[self.TYPE_COLUMN].value_counts()
        latencies = df_results[self.LATENCY_COLUMN].astype(float)

        return OperationalMetrics(
            total_items=total,
            found=found,
            not_found=int(status_counts.get(MatchStatus.NOT_FOUND.value, 0)),
            error=int(status_counts.get(MatchStatus.ERROR.value, 0)),
            candidates_by_type={t.value: int(type_counts.get(t.value, 0)) for t in CandidateType},
            candidate_found_rate=found / total if total else 0.0,
            mean_latency_ms=float(latencies.mean()) if total else 0.0,
            p95_latency_ms=float(latencies.quantile(0.95)) if total else 0.0,
            input_tokens=self._sum(df_results, "input_tokens"),
            output_tokens=self._sum(df_results, "output_tokens"),
        )

    @staticmethod
    def _sum(df: pd.DataFrame, column: str) -> int:
        """Soma inteira de uma coluna numérica opcional.

        Args:
            df: DataFrame de saída.
            column: Coluna a somar.

        Returns:
            A soma, ou 0 se a coluna não existir.
        """
        if column not in df:
            return 0
        return int(pd.to_numeric(df[column], errors="coerce").fillna(0).sum())
