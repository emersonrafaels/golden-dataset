"""Montagem dos prompts (pt-BR) dos agentes de match contextual.

Os textos ficam em `config/prompts.toml`. O prompt leva o item do orçamento e os
candidatos recuperados da KB do agente, com os campos de enriquecimento que o modelo
usa para decidir (sinônimos, "não confundir com", unidades compatíveis, dimensões).
"""

from __future__ import annotations

import string
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict

from verificador.config import PromptTemplateSettings
from verificador.knowledge import CatalogItem
from verificador.models.schemas import BudgetItem, CandidateType

MISSING_UNIT_TEXT = "não informada"
NO_CANDIDATES_TEXT = "(a busca não recuperou candidatos)"


class RenderedPrompt(BaseModel):
    """Prompt pronto para envio: instrução de sistema e mensagem do usuário."""

    model_config = ConfigDict(frozen=True)

    system: str
    user: str


def render_candidates(candidates: Sequence[CatalogItem]) -> str:
    """Lista numerada dos candidatos com os campos da KB que pesam na decisão.

    Args:
        candidates: Itens recuperados da KB, na ordem da busca.

    Returns:
        Texto em pt-BR, um bloco por candidato.
    """
    if not candidates:
        return NO_CANDIDATES_TEXT

    def join(values: Sequence[str]) -> str:
        """Valores separados por '; ' (ou '—' se vazio)."""
        return "; ".join(values) if values else "—"

    blocks = []
    for position, c in enumerate(candidates, start=1):
        dimension = (
            f"sim ({join(c.dimensions)}); substituível: {c.replaceable_by_other_dimension}"
            if c.dimension_sensitive
            else "não"
        )
        blocks.append(
            f"{position}. code={c.code} | {c.technical_name} | unidade {c.unit}\n"
            f"   intenção técnica: {c.technical_intent or '—'} | tipo: {c.item_type or '—'}\n"
            f"   sinônimos: {join(c.synonyms)}\n"
            f"   não confundir com: {join(c.do_not_confuse_with)}\n"
            f"   unidades compatíveis: {join(c.compatible_units)}"
            f" | sensível à dimensão: {dimension}\n"
            f"   query contextual: {c.contextual_query or '—'}"
        )
    return "\n".join(blocks)


class PromptBuilder:
    """Preenche os templates de um agente com os dados do item e os candidatos.

    Valida na criação que os templates só usam variáveis conhecidas, para que um
    erro de digitação no TOML falhe na subida do pipeline, e não no meio do lote.
    """

    ALLOWED_FIELDS = frozenset(
        {
            "agent_name",
            "catalog",
            "candidate_type",
            "threshold",
            "item_name",
            "unit",
            "top_k",
            "candidates",
            "response_format",
        }
    )

    def __init__(self, template: PromptTemplateSettings, response_format: str) -> None:
        """Guarda os templates e valida as variáveis usadas neles.

        Args:
            template: Prompts de sistema e de usuário do agente.
            response_format: Template do formato de resposta comum a todos os agentes.

        Raises:
            ValueError: Se algum template usar variável fora de `ALLOWED_FIELDS`.
        """
        self._template = template
        self._response_format = response_format
        for name, text in (
            ("system", template.system),
            ("user", template.user),
            ("response_format", response_format),
        ):
            self._check_fields(name, text)

    @classmethod
    def _check_fields(cls, name: str, text: str) -> None:
        """Garante que o template só referencia variáveis permitidas.

        Args:
            name: Nome do template, usado na mensagem de erro.
            text: Texto do template no formato de `str.format`.

        Raises:
            ValueError: Se o template usar variável fora de `ALLOWED_FIELDS`.
        """
        used = {field for _, field, _, _ in string.Formatter().parse(text) if field}
        unknown = used - cls.ALLOWED_FIELDS
        if unknown:
            raise ValueError(f"template {name!r} usa variáveis desconhecidas: {sorted(unknown)}")

    def build(
        self,
        item: BudgetItem,
        agent_name: str,
        catalog: str,
        candidate_type: CandidateType,
        threshold: float,
        candidates: Sequence[CatalogItem] = (),
        top_k: int = 0,
    ) -> RenderedPrompt:
        """Devolve os prompts de sistema e de usuário preenchidos para o item.

        Args:
            item: Item de orçamento (nome e unidade).
            agent_name: Nome de exibição do agente.
            catalog: Nome do catálogo consultado.
            candidate_type: Tipo de candidato que o agente devolve.
            threshold: Limiar de score do agente, exibido com vírgula decimal.
            candidates: Itens recuperados da KB, na ordem da busca.
            top_k: Quantidade de candidatos pedida à busca.

        Returns:
            Prompts de sistema e de usuário preenchidos, sem espaços nas pontas.
        """
        values = {
            "agent_name": agent_name,
            "catalog": catalog,
            "candidate_type": candidate_type.value,
            "threshold": f"{threshold:.2f}".replace(".", ","),
            "item_name": item.item_name,
            "unit": item.unit or MISSING_UNIT_TEXT,
            "top_k": str(top_k or len(candidates)),
            "candidates": render_candidates(candidates),
        }
        values["response_format"] = self._response_format.format(**values).strip()
        return RenderedPrompt(
            system=self._template.system.format(**values).strip(),
            user=self._template.user.format(**values).strip(),
        )
