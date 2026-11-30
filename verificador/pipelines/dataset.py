"""Leitura e validação do dataset de itens de orçamento."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
from loguru import logger

from verificador.config.settings import DatasetSettings
from verificador.models.schemas import BudgetItem


class DatasetValidationError(ValueError):
    """O CSV de entrada não atende ao contrato mínimo do pipeline."""


class BudgetItemLoader:
    """Carrega o CSV de itens com pandas e valida a estrutura antes da inferência.

    Regras: colunas obrigatórias presentes, IDs e nomes preenchidos e IDs únicos.
    A coluna de unidade é opcional.
    """

    def __init__(self, settings: DatasetSettings) -> None:
        """Guarda os parâmetros de leitura do CSV.

        Args:
            settings: Nomes das colunas, separador e encoding do CSV.
        """
        self._settings = settings

    @property
    def required_columns(self) -> list[str]:
        """Colunas que precisam existir no CSV."""
        return [self._settings.id_column, self._settings.name_column]

    @property
    def unit_column(self) -> str | None:
        """Coluna opcional da unidade do item (None se não configurada)."""
        return self._settings.unit_column

    def load(self, path: Path) -> pd.DataFrame:
        """Lê o CSV como texto (preserva zeros à esquerda nos IDs) e valida.

        Args:
            path: Caminho do CSV de entrada.

        Returns:
            DataFrame com todas as colunas como texto.

        Raises:
            FileNotFoundError: Se o arquivo não existir.
            DatasetValidationError: Se o CSV não atender ao contrato mínimo.
        """
        if not path.exists():
            raise FileNotFoundError(f"dataset de entrada não encontrado: {path}")
        df = pd.read_csv(
            path,
            sep=self._settings.separator,
            encoding=self._settings.encoding,
            dtype=str,
            keep_default_na=False,
        )
        self.validate(df)
        logger.info(
            "Dataset carregado: {rows} itens de {path}",
            rows=len(df),
            path=str(path),
            event="dataset_loaded",
        )
        return df

    def validate(self, df: pd.DataFrame) -> None:
        """Valida um DataFrame já em memória; levanta `DatasetValidationError`.

        Args:
            df: Dataset de itens de orçamento.

        Raises:
            DatasetValidationError: Se faltar coluna obrigatória, o dataset estiver
                vazio, houver ID ou nome em branco, ou houver IDs repetidos.
        """
        missing = [col for col in self.required_columns if col not in df.columns]
        if missing:
            raise DatasetValidationError(f"colunas obrigatórias ausentes: {missing}")
        if df.empty:
            raise DatasetValidationError("dataset de entrada sem registros")

        for column in self.required_columns:
            blank = df[column].isna() | (df[column].astype(str).str.strip() == "")
            if blank.any():
                rows = (df.index[blank] + 2).tolist()  # +2: cabeçalho e base 1 do CSV
                raise DatasetValidationError(f"coluna {column} vazia nas linhas {rows}")

        ids = df[self._settings.id_column].astype(str).str.strip()
        duplicated = ids[ids.duplicated()].unique().tolist()
        if duplicated:
            raise DatasetValidationError(f"{self._settings.id_column} duplicado: {duplicated}")

    def to_item(self, row: pd.Series) -> BudgetItem:
        """Converte uma linha do DataFrame no modelo enviado aos agentes.

        Args:
            row: Linha do dataset de entrada.

        Returns:
            Item de orçamento validado.

        Raises:
            pydantic.ValidationError: Se o ID ou o nome estiverem vazios.
        """
        unit_column = self._settings.unit_column
        unit = row.get(unit_column) if unit_column else None
        return BudgetItem(
            item_id=str(row[self._settings.id_column]),
            item_name=str(row[self._settings.name_column]),
            unit=unit,
        )
