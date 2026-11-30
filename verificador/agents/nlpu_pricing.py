"""Agente NLPU Pricing: itens fora da LPU com preço de referência."""

from __future__ import annotations

from verificador.agents.base import CatalogMatchAgent
from verificador.knowledge import CatalogItem
from verificador.models.schemas import CandidateType


def format_brl(value: float) -> str:
    """Formata valor monetário no padrão brasileiro (1.234,56).

    Args:
        value: Valor em reais.

    Returns:
        Valor com ponto de milhar e vírgula decimal, sem o símbolo `R$`.
    """
    return f"{value:,.2f}".replace(",", "#").replace(".", ",").replace("#", ".")


class NlpuPricingAgent(CatalogMatchAgent):
    """Compara o item com a base NLPU Pricing (itens previstos para entrar na LPU)."""

    name = "nlpu_pricing"
    candidate_type = CandidateType.NLPU_PRICING

    def reference_detail(self, reference: CatalogItem) -> str:
        """Preço de referência do item na tabela NLPU Pricing.

        Args:
            reference: Item da tabela NLPU aceito como candidato.

        Returns:
            Frase com o preço por unidade, ou aviso de que não há preço cadastrado.
        """
        price = reference.metadata.get("reference_price")
        if not isinstance(price, int | float):
            return "Tabela NLPU Pricing sem preço de referência para o item."
        value = format_brl(float(price))
        return f"Preço de referência fictício na tabela NLPU: R$ {value}/{reference.unit}."
