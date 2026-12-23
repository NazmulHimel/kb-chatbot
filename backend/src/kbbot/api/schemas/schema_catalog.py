"""Request and response bodies for the admin schema catalog."""

from __future__ import annotations

from pydantic import BaseModel, Field

from kbbot.application.sql.schema_catalog import (
    MAX_DESCRIPTION_CHARS,
    ColumnCard,
    TableCard,
)


class ColumnCardOut(BaseModel):
    name: str
    type: str
    primary_key: bool
    description: str | None = Field(description="What the SQL model sees: annotation or note")
    note: str | None = Field(description="Comment from the table definition")
    annotation: str | None = Field(description="Admin description (wins over the note)")
    references: str | None = Field(description='Join target, e.g. "customers.id"')
    samples: list[str] = Field(description="The tenant's most common values")
    sensitive: bool = Field(description="Personal data: never sampled")

    @classmethod
    def of(cls, column: ColumnCard) -> ColumnCardOut:
        return cls(
            name=column.name,
            type=column.type,
            primary_key=column.primary_key,
            description=column.description,
            note=column.note,
            annotation=column.annotation,
            references=column.references,
            samples=list(column.samples),
            sensitive=column.sensitive,
        )


class TableCardOut(BaseModel):
    name: str
    description: str | None
    note: str | None
    annotation: str | None
    columns: list[ColumnCardOut]
    text: str = Field(description="The card as embedded and as shown to the SQL model")
    version: str = Field(description="Of the admin descriptions; send it back when saving")

    @classmethod
    def of(cls, card: TableCard) -> TableCardOut:
        return cls(
            name=card.name,
            description=card.description,
            note=card.note,
            annotation=card.annotation,
            columns=[ColumnCardOut.of(c) for c in card.columns],
            text=card.text,
            version=card.version,
        )


class TableSummary(BaseModel):
    name: str
    description: str | None
    columns: int
    annotated: int = Field(description="Columns with an admin description")


class TableList(BaseModel):
    items: list[TableSummary]


class TableAnnotationIn(BaseModel):
    """The table's complete set of admin descriptions (missing or blank ones are removed)."""

    description: str | None = Field(default=None, max_length=MAX_DESCRIPTION_CHARS)
    columns: dict[str, str | None] = Field(
        default_factory=dict, description="Column name -> description"
    )
    version: str | None = Field(
        default=None,
        description="As read with the table: 409 if other descriptions were saved since",
    )


class SchemaIndexRequest(BaseModel):
    tables: list[str] | None = Field(
        default=None, max_length=200, description="Only these tables (default: all)"
    )
