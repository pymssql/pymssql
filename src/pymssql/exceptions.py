"""DB-API 2.0 exception classes of pymssql.

The hierarchy is::

    Exception
    |
    +-- Warning
    |
    +-- Error
        |
        +-- InterfaceError
        |   |
        |   +-- ColumnsWithoutNamesError
        |
        +-- DatabaseError
            |
            +-- DataError
            +-- OperationalError
            +-- IntegrityError
            +-- InternalError
            +-- ProgrammingError
            +-- NotSupportedError

All classes are also available in the :mod:`pymssql` namespace.
"""


from __future__ import annotations

import dataclasses as _dataclasses


@_dataclasses.dataclass(frozen=True)
class ServerMessage:
    """A message of the server, an item of :attr:`DatabaseError.messages`.

    The fields are ``number``, ``severity``, ``state``, ``server``, ``procedure``,
    ``line`` and ``text``. ``server``, ``procedure`` and ``text`` are :class:`str`,
    the others :class:`int`; ``procedure`` is empty outside stored procedures.

    Note:
        ``ServerMessage`` isn't part of :pep:`249` but a pymssql extension.

    .. versionadded:: 2.4.9
    """

    number: int
    severity: int
    state: int
    server: str
    procedure: str
    line: int
    text: str


# exception hierarchy
class Warning(Exception):
    """Raised for important warnings, like data truncations while inserting.

    A subclass of :exc:`Exception`.
    """


class Error(Exception):
    """Base class of all other error exceptions.

    You can use it to catch all errors with one single ``except`` statement. A
    subclass of :exc:`Exception`.
    """


class InterfaceError(Error):
    """Raised for errors related to the database interface, not the database.

    A subclass of :exc:`Error`.
    """


class DatabaseError(Error):
    """Raised for errors that are related to the database.

    A subclass of :exc:`Error`. It and its subclasses have attributes with the
    details of the error, as the server or DB-Library reported it. They are a
    pymssql extension to the DB-API 2.0. In an exception without such details,
    ``messages`` is empty and the other attributes are ``None``.

    Attributes:
        number (int): The error number, the same as ``args[0]`` in most cases.
        severity (int): The severity level.
        state (int): The error state. If the connection failed, the error code of the
            operating system, e.g. 111 for a refused connection on Linux.
        server (str): The name of the server that reported the error.
        procedure (str): The stored procedure that caused the error, or empty.
        line (int): The line number in the batch or procedure.
        messages (tuple[ServerMessage]): The errors the server reported for the
            operation, in order, as far as they arrived before the rest of it was
            cancelled. The other attributes describe the one that was raised.

    .. versionadded:: 2.4.9
        The attributes.
    """

    number: int | None = None
    severity: int | None = None
    state: int | None = None
    server: str | None = None
    procedure: str | None = None
    line: int | None = None
    messages: tuple[ServerMessage, ...] = ()


class DataError(DatabaseError):
    """Raised for errors caused by problems with the processed data.

    Examples are division by zero and a numeric value out of range. A subclass
    of :exc:`DatabaseError`.
    """


class OperationalError(DatabaseError):
    """Raised for errors related to the database's operation.

    These errors are not necessarily under the control of the programmer, e.g.
    an unexpected disconnect occurs, the data source name is not found, a
    transaction could not be processed, or a memory allocation error occurred
    during processing. A subclass of :exc:`DatabaseError`.
    """


class IntegrityError(DatabaseError):
    """Raised when the relational integrity of the database is affected.

    An example is a failed foreign key check. A subclass of :exc:`DatabaseError`.
    """


class InternalError(DatabaseError):
    """Raised when the database encounters an internal error.

    Examples are a cursor that is not valid anymore and a transaction that is
    out of sync. A subclass of :exc:`DatabaseError`.
    """


class ProgrammingError(DatabaseError):
    """Raised for programming errors.

    Examples are a table that is not found or already exists, a syntax error in
    the SQL statement, and a wrong number of parameters. A subclass of
    :exc:`DatabaseError`.
    """


class NotSupportedError(DatabaseError):
    """Raised when a method or API is used that the database does not support.

    An example is a :meth:`~pymssql.Connection.rollback` on a connection that
    does not support transactions or has them turned off. A subclass of
    :exc:`DatabaseError`.
    """


class ColumnsWithoutNamesError(InterfaceError):
    """Raised when rows are returned as dicts but some columns have no names.

    :meth:`pymssql.Cursor.execute` raises it when ``as_dict=True`` was passed to
    :func:`pymssql.connect` or :meth:`pymssql.Connection.cursor` and the result
    of the query has columns without names. A subclass of :exc:`InterfaceError`.

    Note:
        ``ColumnsWithoutNamesError`` isn't a :pep:`249` exception but a pymssql
        extension.

    Args:
        columns_without_names (list[int]): The 0-based indexes of the columns
            that have no names.
    """

    columns_without_names: list[int]
    """The 0-based indexes of the columns that have no names."""

    def __init__(self, columns_without_names: list[int]) -> None:
        super().__init__(columns_without_names)
        self.columns_without_names = columns_without_names

    def __str__(self) -> str:
        return (
            "Specified as_dict=True and "
            "there are columns with no names: %r"
            % (self.columns_without_names,)
        )


# Do not export it from pymssql, which imports * from here.
del annotations
