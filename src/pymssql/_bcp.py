"""SQL Server column metadata and staging for bulk copy."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from itertools import chain, islice
from typing import NamedTuple, TypeVar
from uuid import uuid4

from pymssql._mssql import MSSQLConnection, ROW_FORMAT_TUPLE
from pymssql._sql_name import bulk_copy_column_source


_Row = TypeVar("_Row")

# FreeTDS rejects a missing value for these NOT NULL types in tds7_send_record.
# Other wire types (including DATETIME2 and VARCHAR) already allow defaults.
_NEED_STAGING = {
    "bigint", "bit", "datetime", "decimal", "float", "int", "money", "numeric",
    "real", "smalldatetime", "smallint", "smallmoney", "tinyint",
}


def _quote_ident(name: str) -> str:
    return "[" + name.replace("]", "]]") + "]"


class _BcpColumn(NamedTuple):
    name: str
    system_type_name: str | None
    max_length: int
    precision: int
    scale: int
    collation: str | None
    is_identity: bool
    required: bool
    has_default: bool

    def stage_ddl(self) -> str:
        """Make the staging column nullable without copying defaults or identity."""
        sql_type = self.system_type_name
        if sql_type is None:
            raise ValueError(f"Unknown type for bulk copy column {self.name!r}")
        if sql_type in ("char", "varchar", "nchar", "nvarchar", "binary", "varbinary"):
            length = self.max_length
            if sql_type in ("nchar", "nvarchar"):
                length //= 2
            sql_type += f"({length if length >= 0 else 'max'})"
        elif sql_type in ("numeric", "decimal"):
            sql_type += f"({self.precision},{self.scale})"
        elif sql_type in ("datetime2", "datetimeoffset", "time"):
            sql_type += f"({self.scale})"
        if self.collation:
            sql_type += f" COLLATE {self.collation}"
        return f"{_quote_ident(self.name)} {sql_type} NULL"


def _fetch_bcp_columns(conn: MSSQLConnection, table_name: str) -> dict[int, _BcpColumn]:
    """Key the current query's rows by one-based BCP position, not sparse catalog ID."""
    columns_view, lookup_name = bulk_copy_column_source(table_name)
    # SQL Server generates identity, computed and rowversion (189) values itself.
    conn.execute_query(
        "SELECT name, TYPE_NAME(system_type_id), max_length, precision, scale, "
        "collation_name, is_identity, "
        "CAST(CASE WHEN is_nullable = 0 AND is_identity = 0 AND is_computed = 0 "
        "AND system_type_id <> 189 THEN 1 ELSE 0 END AS bit), "
        "CAST(default_object_id AS bit) "
        f"FROM {columns_view} WHERE object_id = OBJECT_ID(%s) ORDER BY column_id",
        lookup_name,
    )
    rows = conn.get_iterator(ROW_FORMAT_TUPLE)
    return {position: _BcpColumn._make(row) for position, row in enumerate(rows, 1)}


def _staging_columns(columns: dict[int, _BcpColumn], sent_ids: Sequence[int]) -> list[_BcpColumn]:
    """Stage only if every omitted required column can take a server default."""
    sent = set(sent_ids)
    omitted = [col for pos, col in columns.items() if col.required and pos not in sent]
    if not any(col.system_type_name in _NEED_STAGING for col in omitted):
        return []
    if not all(col.has_default for col in omitted):
        return []
    try:
        return [columns[pos] for pos in sent_ids]
    except KeyError as exc:
        raise ValueError(f"Unknown bulk copy column id {exc.args[0]}") from exc


def _batches(rows: Iterable[_Row], size: int) -> Iterator[Iterator[_Row]]:
    """Stream one batch at a time. The caller consumes each batch before advancing."""
    it = iter(rows)
    for first in it:
        yield chain((first,), islice(it, size - 1) if size > 0 else it)


@contextmanager
def _staging_table(
    conn: MSSQLConnection, target: str, columns: list[_BcpColumn], tablock: bool
) -> Iterator[tuple[str, str]]:
    """Provide a local staging table and the INSERT for each completed batch."""
    stage = f"#pymssql_bcp_{uuid4().hex}"
    ddl = ", ".join(col.stage_ddl() for col in columns)
    names = ", ".join(_quote_ident(col.name) for col in columns)
    hint = " WITH (TABLOCK)" if tablock else ""
    insert = f"INSERT INTO {target}{hint} ({names}) SELECT {names} FROM {stage}"
    conn.execute_non_query(f"CREATE TABLE {stage} ({ddl})")
    try:
        if any(col.is_identity for col in columns):
            conn.execute_non_query(f"SET IDENTITY_INSERT {target} ON")
            try:
                yield stage, insert
            finally:
                conn.execute_non_query(f"SET IDENTITY_INSERT {target} OFF")
        else:
            yield stage, insert
    finally:
        conn.execute_non_query(f"DROP TABLE {stage}")
