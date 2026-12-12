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

    A subclass of :exc:`Error`.
    """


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
