"""Leitura das bases de itens de origem (por enquanto, CSVs fictícios em data/sources)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pandas as pd
from loguru import logger

from verificador.knowledge.models import SourceItem

REQUIRED_COLUMNS: tuple[str, ...] = ("code", "technical_name", "unit")


class SourceValidationError(ValueError):
    """A base de origem não atende ao contrato mínimo (colunas, códigos únicos)."""


def file_sha256(path: Path) -> str:
    """Hash SHA-256 do conteúdo de um arquivo.

    Args:
        path: Arquivo a ler.

    Returns:
        Hash hexadecimal.
    """
    return hashlib.sha256(path.read_bytes()).hexdigest()


class SourceCatalogLoader:
    """Lê uma base de itens de origem: nome técnico, unidade e atributos do catálogo.

    Na produção a base vem do banco (LPU, Material Banco, NLPU Pricing); aqui é um
    CSV com as colunas obrigatórias `code`, `technical_name` e `unit`. As demais
    colunas viram `metadata` do item (preço por região, código LPU, fornecimento...).
    """

    def load(self, path: Path) -> list[SourceItem]:
        """Lê e valida a base de origem.

        Args:
            path: CSV da base de itens.

        Returns:
            Itens da base, na ordem do arquivo.

        Raises:
            FileNotFoundError: Se o arquivo não existir.
            SourceValidationError: Se faltar coluna obrigatória, houver campo
                obrigatório vazio ou código repetido.
        """
        if not path.exists():
            raise FileNotFoundError(f"base de origem não encontrada: {path}")
        df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8")
        missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
        if missing:
            raise SourceValidationError(f"{path.name}: colunas obrigatórias ausentes: {missing}")
        for column in REQUIRED_COLUMNS:
            blank = df[column].str.strip() == ""
            if blank.any():
                rows = (df.index[blank] + 2).tolist()  # +2: cabeçalho e base 1 do CSV
                raise SourceValidationError(f"{path.name}: coluna {column} vazia nas linhas {rows}")
        duplicated = df["code"][df["code"].duplicated()].unique().tolist()
        if duplicated:
            raise SourceValidationError(f"{path.name}: code duplicado: {duplicated}")

        extra = [c for c in df.columns if c not in REQUIRED_COLUMNS]
        items = [
            SourceItem(
                code=row["code"],
                technical_name=row["technical_name"],
                unit=row["unit"],
                metadata={c: self._typed(row[c]) for c in extra if row[c].strip()},
            )
            for row in df.to_dict(orient="records")
        ]
        logger.debug(
            "Base de origem carregada: {items} itens de {path}",
            items=len(items),
            path=str(path),
            event="source_loaded",
        )
        return items

    @staticmethod
    def _typed(value: str) -> str | float:
        """Converte texto numérico em float (preços); o resto fica como texto.

        Args:
            value: Célula do CSV.

        Returns:
            O número, se a célula for numérica; senão, o texto sem espaços nas pontas.
        """
        text = value.strip()
        try:
            return float(text)
        except ValueError:
            return text
