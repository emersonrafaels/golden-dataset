"""Agente Não LPU -> LPU: converte em LPU o item escrito de outra forma."""

from __future__ import annotations

from verificador.agents.base import CatalogMatchAgent
from verificador.agents.nlpu_pricing import format_brl
from verificador.knowledge import CatalogItem
from verificador.models.schemas import CandidateType


class LpuAgent(CatalogMatchAgent):
    """Compara o item fora do catálogo com a base de itens LPU enriquecida."""

    name = "lpu"
    candidate_type = CandidateType.LPU

    def reference_detail(self, reference: CatalogItem) -> str:
        """Código LPU para o qual o item foi convertido e o preço de referência (Sudeste).

        Args:
            reference: Item da LPU aceito como candidato.

        Returns:
            Frase com o código LPU (ou o código da base, se não houver) e o preço.
        """
        code = reference.metadata.get("lpu_code", reference.code)
        text = f"Item convertido para o código LPU fictício {code}."
        price = reference.metadata.get("price_southeast")
        if isinstance(price, int | float):
            text += f" Preço fictício (Sudeste): R$ {format_brl(float(price))}/{reference.unit}."
        return text
