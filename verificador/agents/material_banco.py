"""Agente Material Banco: itens fornecidos pelo próprio banco."""

from __future__ import annotations

from verificador.agents.base import CatalogMatchAgent
from verificador.knowledge import CatalogItem
from verificador.models.schemas import CandidateType


class MaterialBancoAgent(CatalogMatchAgent):
    """Compara o item com a base de materiais fornecidos pelo banco.

    Um FOUND aqui indica que a construtora não deveria cobrar o item.
    """

    name = "material_banco"
    candidate_type = CandidateType.MATERIAL_BANCO

    def reference_detail(self, reference: CatalogItem) -> str:
        """Aviso de que o material é fornecido pelo banco.

        Args:
            reference: Material do banco aceito como candidato.

        Returns:
            Frase informando o fornecimento e que o item não deve ser cobrado.
        """
        supply = reference.metadata.get("supply", "fornecido pelo banco")
        return f"Material {supply}: não deve ser cobrado pela construtora."
