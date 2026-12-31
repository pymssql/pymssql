# cython: freethreading_compatible=True
# Keep the line above first: Cython ignores directives placed after the docstring.
"""DB-SIG compliant module for communicating with MS SQL servers"""
# pymssql.pyx
#
#   Copyright (C) 2003 Joon-cheol Park <jooncheol@gmail.com>
#                 2008 Andrzej Kukula <akukula@gmail.com>
#                 2009 Damien Churchill <damoxc@gmail.com>
#
# This library is free software; you can redistribute it and/or
# modify it under the terms of the GNU Lesser General Public
# License as published by the Free Software Foundation; either
# version 2.1 of the License, or (at your option) any later version.
#
# This library is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
# Lesser General Public License for more details.
#
# You should have received a copy of the GNU Lesser General Public
# License along with this library; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston,
# MA  02110-1301  USA

import datetime
import time
from collections.abc import Sequence

from pymssql import _mssql
from pymssql cimport _mssql
from cpython cimport bool
from .sqlfront cimport BYTE

cdef extern from "version.h":
    const char *PYMSSQL_VERSION

__author__ = 'Damien Churchill <damoxc@gmail.com>'
#: pymssql version as a string, including any (:pep:`440`) suffixes,
#: e.g. ``"2.1.0.dev2"``, ``"2.2.0.dev"``.
__full_version__ = PYMSSQL_VERSION.decode('ascii')
#: pymssql version as a string, e.g. ``"2.1.1"``, ``"2.2.0"``.
__version__ = '.'.join(__full_version__.split('.')[:3])
#: pymssql version as a tuple, which is easier to parse and compare in code,
#: e.g. ``(2, 1, 1)``, ``(2, 2, 0)``.
#:
#: .. versionadded:: 2.2.0
VERSION = tuple(int(c) if c.isdigit() else c for c in __full_version__.split('.')[:3])

# Strives for compliance with DB-API 2.0 (PEP 249)
# http://www.python.org/dev/peps/pep-0249/
#: ``'2.0'``: pymssql strives for compliance with DB-API 2.0 (:pep:`249`).
apilevel = '2.0'

#: ``1``: the module may be shared between threads, but connections may not.
threadsafety = 1

#: ``'pyformat'``: pymssql uses extended Python format codes, e.g. ``%s`` and
#: ``%(name)s``.
paramstyle = 'pyformat'

# Singleton for parameterless queries
NoParams = _mssql.NoParams

from pymssql._mssql import set_wait_callback
from pymssql.exceptions import *

# store a tuple of programming error codes
cdef object prog_errors = (
    102,    # syntax error
    207,    # invalid column name
    208,    # invalid object name
    2812,   # unknown procedure
    4104    # multi-part identifier could not be bound
)

# store a tuple of integrity error codes
cdef object integrity_errors = (
    515,    # NULL insert
    547,    # FK related
    2601,   # violate unique index
    2627,   # violate UNIQUE KEY constraint
)

class DBAPIType:

    def __init__(self, value):
        self.value = value

    def __cmp__(self, other):
        if other == self.value:
            return 0
        if other < self.value:
            return 1
        else:
            return -1

    def __eq__(self, other):
        return (other == self.value)

    def __repr__(self):
        return '<DBAPIType %s>' % self.value

STRING = DBAPIType(_mssql.STRING)
BINARY = DBAPIType(_mssql.BINARY)
NUMBER = DBAPIType(_mssql.NUMBER)
DATETIME = DBAPIType(_mssql.DATETIME)
DECIMAL = DBAPIType(_mssql.DECIMAL)

Date = datetime.date
Time = datetime.time
Timestamp = datetime.datetime
DateFromTicks = lambda ticks: Date(*time.localtime(ticks)[:3])
TimeFromTicks = lambda ticks: Time(*time.localtime(ticks)[3:6])
TimestampFromTicks = lambda ticks: Timestamp(*time.localtime(ticks)[:6])
Binary = bytearray


def row2dict(row):
    """Filter dict so it only has string keys; used when as_dict == True"""
    return dict([(k, v) for k, v in row.items() if hasattr(k, 'startswith')])

# stored procedure output parameter
cdef class output:
    """An output parameter of a stored procedure.

    Pass an instance in the *parameters* of :meth:`Cursor.callproc` to bind an
    output parameter. :meth:`Cursor.callproc` returns the parameters with the
    output values filled in.

    A pymssql extension to the DB-API 2.0.

    Args:
        param_type (type): The Python type of the parameter, e.g. :class:`int` or
            :class:`str`. It selects the SQL Server type of the parameter.
        value: The input value of the parameter, ``None`` by default.

    Note:
        The number of decimals of a :class:`decimal.Decimal` *value* is that of the
        result, so with ``Decimal('0')`` the server rounds 1.50 to 2. Without a value
        the result is exact if the procedure declares the parameter as ``decimal`` or
        ``numeric``. A ``money`` result is rounded to 2 decimals and a ``float`` result
        to 6 digits then. For ``money`` pass ``Decimal('0.0000')`` to avoid that; the
        procedure gets 0 instead of NULL. For ``float`` use ``output(float)``.

        A :class:`str` result is cut to 4000 characters and a :class:`bytes` result to
        8000 bytes, unless *value* is longer than that.

    Example:
        >>> cursor.callproc('CountPersons', ('John', pymssql.output(int)))
        ('John', 4)
    """

    cdef object _type
    cdef object _value

    property type:
        """
        This is the type of the parameter.
        """
        def __get__(self):
            return self._type

    property value:
        """
        This is the value of the parameter.
        """
        def __get__(self):
            return self._value


    def __init__(self, param_type, value=None):
        self._type = param_type
        self._value = value


# Describes the columns of a bulk_copy() target. Both branches number columns by
# position, as BCP does; sys.columns.column_id has gaps after a column is dropped.
_BULK_COPY_COLUMNS_SQL = """
DECLARE @name nvarchar(max), @sql nvarchar(max), @tbl sysname, @db sysname;
DECLARE @old_tds bit;
SELECT @name = %s, @old_tds = %d;
IF OBJECT_ID(N'sys.dm_exec_describe_first_result_set') IS NOT NULL
BEGIN
    -- The server resolves the name as in any SELECT, which is not executed.
    SET @name = N'SELECT * FROM ' + @name;
    SET @sql = N'SELECT column_ordinal AS position, is_identity_column AS is_identity,
        TYPE_NAME(system_type_id) AS type_name, scale
    FROM sys.dm_exec_describe_first_result_set(@name, NULL, 0)
    WHERE system_type_id IS NOT NULL';
    -- Before TDS 7.3 date, time, datetime2 and datetimeoffset are described as
    -- nvarchar. Look up the real types of the source columns.
    IF @old_tds = 1
        SELECT TOP (1) @db = source_database
        FROM sys.dm_exec_describe_first_result_set(@name, NULL, 1)
        WHERE source_database IS NOT NULL;
    IF @db IS NOT NULL
        SET @sql = N'SELECT r.column_ordinal AS position, r.is_identity_column AS is_identity,
            TYPE_NAME(COALESCE(c.system_type_id, r.system_type_id)) AS type_name,
            COALESCE(c.scale, r.scale) AS scale
        FROM sys.dm_exec_describe_first_result_set(@name, NULL, 1) AS r
        -- Do not search sys.objects for the table. That reads the rows of other
        -- tables too, and waits for sessions that have not committed a new table.
        LEFT JOIN ' + QUOTENAME(@db) + N'.sys.columns AS c
        ON r.source_database = @db
            AND c.object_id = OBJECT_ID(QUOTENAME(r.source_database) + N''.''
                + QUOTENAME(r.source_schema) + N''.'' + QUOTENAME(r.source_table))
            AND c.name = r.source_column COLLATE Latin1_General_BIN2
        -- The key columns of the table under a view are added as hidden ones.
        WHERE r.system_type_id IS NOT NULL AND r.is_hidden = 0';
END
ELSE
BEGIN
    -- Before SQL Server 2012. sys.columns covers one database only, and
    -- OBJECT_ID('#t') is NULL outside tempdb.
    SET @tbl = PARSENAME(@name, 1);
    SET @db = PARSENAME(@name, 3);
    IF LEFT(@tbl, 1) = N'#'
        SELECT @db = N'tempdb', @name = N'tempdb..' + QUOTENAME(@tbl);
    SET @sql = N'SELECT ROW_NUMBER() OVER (ORDER BY column_id) AS position, is_identity,
        TYPE_NAME(system_type_id) AS type_name, scale
    FROM ' + ISNULL(QUOTENAME(@db) + N'.', N'') + N'sys.columns
    WHERE object_id = OBJECT_ID(@name)';
END
EXEC sp_executesql @sql, N'@name nvarchar(max), @db sysname', @name, @db;
"""


######################
## Connection class ##
######################
cdef class Connection:
    """A connection to an MS SQL Server database.

    Create instances with :func:`pymssql.connect`, not directly; the constructor
    is internal.

    A connection is a context manager: leaving the ``with`` block closes it,
    which rolls back any uncommitted transaction.

    Example:
        >>> with pymssql.connect(server, user, password, 'tempdb') as conn:
        ...     with conn.cursor() as cursor:
        ...         cursor.execute('SELECT 1')
        ...         cursor.fetchone()
        (1,)
    """

    cdef bool _as_dict
    cdef bool _autocommit
    cdef _mssql.MSSQLConnection conn
    cdef int _arraysize

    property as_dict:
        """bool: Whether cursors created by this connection return rows as dicts.

        When ``True``, cursors return each row as a dictionary rather than a tuple.
        :meth:`cursor` uses this value unless its *as_dict* argument is given.
        Read/write.
        """
        def __get__(self):
            return self._as_dict
        def __set__(self, value):
            self._as_dict = value

    property autocommit_state:
        """bool: The current state of autocommit on the connection.

        Change it with :meth:`autocommit`.
        """
        def __get__(self):
            return self._autocommit

    property _conn:
        """
        INTERNAL PROPERTY. Returns the _mssql.MSSQLConnection object, and
        raise exception if it's set to None. It's easier than adding the
        necessary checks to every other method.

        :meta private:
        """
        def __get__(self):
            if self.conn is None:
                raise InterfaceError('Connection is closed.')
            return self.conn

    property arraysize:
        """int: The default number of rows :meth:`Cursor.fetchmany` fetches.

        :meth:`cursor` passes it to new cursors unless its *arraysize* argument is
        given. It defaults to 1, meaning a single row at a time. Read/write.

        Raises:
            ValueError: The new value is less than 0.
        """
        def __get__(self):
            return self._arraysize

        def __set__(self, value):
            cdef int val = int(value)
            if val < 0:
                raise ValueError("The 'arraysize' attribute must be >= 0.")
            self._arraysize = val

    property server_side_params:
        """bool: Whether query parameters are sent separately from the SQL text.

        It is the *server_side_params* argument of :func:`connect` and applies to
        all cursors of the connection, for the queries sent after it is set.
        Read/write.

        Raises:
            InterfaceError: The connection is closed, or it is set to true and the
                connection uses a TDS version below 7.2.

        .. versionadded:: 2.5.1
        """
        def __get__(self):
            return self._conn.server_side_params

        def __set__(self, value):
            try:
                self._conn.server_side_params = value
            except _mssql.MSSQLDriverException, e:
                raise InterfaceError(e.args[0])

    def __init__(self, conn, as_dict, autocommit, arraysize=1):
        self.conn = conn
        self._autocommit = autocommit
        self.as_dict = as_dict
        self.arraysize = arraysize

        if not autocommit:
            try:
                self._conn.execute_non_query('BEGIN TRAN')
            except Exception, e:
                raise _transaction_error('Cannot start transaction', e)

    def __dealloc__(self):
        if self.conn:
            self.close()

    def autocommit(self, status):
        """Turn autocommit mode on or off.

        By default autocommit mode is off, which means every transaction must be
        committed explicitly if changed data is to be persisted in the database.
        With autocommit mode on, every single operation commits itself as soon as
        it succeeds.

        Turning autocommit on rolls back the open transaction, so commit any
        changes first. It also works if the server has already rolled the
        transaction back. Turning autocommit off starts a new transaction.

        A pymssql extension to the DB-API 2.0.

        Args:
            status (bool): ``True`` to turn autocommit on, ``False`` to turn it
                off. Nothing happens if the mode is already set.

        Raises:
            InterfaceError: The connection is closed.
        """

        if status == self._autocommit:
            return

        if status:
            self._rollback_tran()
        else:
            self._conn.execute_non_query('BEGIN TRAN')

        self._autocommit = status

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()

    def close(self):
        """Close the connection to the database.

        Uncommitted transactions are rolled back implicitly. Closing a closed
        connection does nothing.
        """
        if self.conn:
            self.conn.close()
        self.conn = None

    def commit(self):
        """Commit the current transaction and start a new one.

        You must call this method to persist your data if you leave autocommit at
        its default value, ``False``. It does nothing in autocommit mode. See also
        the :doc:`pymssql examples </pymssql_examples>`.

        Raises:
            InterfaceError: The connection is closed.
            OperationalError: The transaction could not be committed, or a new one
                could not be started. The transaction may still be open, e.g. if the
                error came from an earlier query. If the server had already rolled it
                back, the changes made before that are lost, changes made after it are
                already saved, and a new transaction is started.
        """

        if self._autocommit == True:
            return

        try:
            self._conn.execute_non_query('COMMIT TRAN')
        except Exception, e:
            if isinstance(e, _mssql.MSSQLDatabaseException) and self._conn.connected:
                # The server may have rolled the transaction back already. Start a new
                # one, or later statements commit themselves and later commits fail.
                try:
                    self._conn.execute_non_query('IF @@TRANCOUNT = 0 BEGIN TRAN')
                except _mssql.MSSQLException, begin_error:
                    raise _database_error(OperationalError, e, (
                        f'Cannot commit transaction: {e.args[0]}. '
                        f'Cannot begin transaction: {begin_error.args[0]}',))
            raise _transaction_error('Cannot commit transaction', e)
        try:
            self._conn.execute_non_query('BEGIN TRAN')
        except Exception, e:
            raise _transaction_error('Cannot begin transaction', e)

    def cursor(self, as_dict=None, arraysize=None):
        """Return a new cursor to make queries and fetch results with.

        Args:
            as_dict (bool): Whether the cursor returns rows as dictionaries. When
                ``None``, :attr:`as_dict` of the connection is used.
            arraysize (int): The cursor's :attr:`Cursor.arraysize`. When ``None``
                or ``0``, :attr:`arraysize` of the connection is used.

        Returns:
            Cursor: The new cursor.
        """
        if as_dict is None:
            as_dict = self.as_dict
        return Cursor(self, as_dict, arraysize or self.arraysize)

    def rollback(self):
        """Roll back the current transaction and start a new one.

        It does nothing in autocommit mode. If the server has already rolled the
        transaction back, e.g. after an error that aborted the batch, the error
        about the missing transaction is ignored.

        Raises:
            InterfaceError: The connection is closed.
            _mssql.MSSQLException: The rollback failed for another reason.
            OperationalError: A new transaction could not be started.
        """
        if self._autocommit == True:
            return

        self._rollback_tran()
        try:
            self._conn.execute_non_query('BEGIN TRAN')
        except Exception, e:
            raise _transaction_error('Cannot begin transaction', e)

    cdef _rollback_tran(self):
        try:
            self._conn.execute_non_query('ROLLBACK TRAN')
        except _mssql.MSSQLDatabaseException, e:
            # The server has already rolled the transaction back. Error 3903 says
            # that there is none. Error 3998 comes from the previous query, before
            # ROLLBACK is sent: its transaction could not be committed.
            if e.number not in (3903, 3998):
                raise

    cpdef bulk_copy(self,
                    table_name,
                    elements,
                    column_ids=None,
                    batch_size=1000,
                    tablock=False,
                    check_constraints=False,
                    fire_triggers=False):
        """Insert rows into a table using the Bulk Copy protocol.

        Identity columns keep the values you send (``BCPKEEPIDENTITY``) when they
        are among the target columns. :class:`str` values for ``nchar``,
        ``nvarchar``, ``ntext`` and ``xml`` columns are sent as Unicode.
        *table_name* can be quoted or qualified and can name a temporary table or a
        table in another database (``#t``, ``dbo.#t``, ``"#t"``,
        ``otherdb.dbo.orders``). Double-quoted identifiers require
        ``QUOTED_IDENTIFIER ON`` (the pymssql default).

        Use :class:`datetime.date` only for ``DATE``. Use naive datetimes for
        ``DATETIME`` (1/300-second precision), ``DATETIME2`` and ``SMALLDATETIME``
        (whole minutes only). ``DATETIMEOFFSET`` requires an aware datetime.
        Use naive :class:`datetime.time` only for ``TIME``. ``DATETIME2``,
        ``DATETIMEOFFSET`` and ``TIME`` preserve microseconds up to the column's
        scale. Format dates and times as strings yourself for character columns.

        A row with fewer values than the row before it, or than the table has columns,
        is sent as if ``None`` were given for the missing ones.

        A pymssql extension to the DB-API 2.0.

        Warning:
            Dates, datetimes and times in sequences are checked before copying.
            Iterators are checked as rows are sent. With autocommit enabled,
            an error can leave earlier batches committed. The exception
            does not report how many rows were inserted. Check the target table
            before retrying to avoid duplicates.

            An error that interrupts the rows closes the connection, for example a
            value that cannot be converted or an exception from *elements*. This
            rolls back any uncommitted work, including earlier batches in the same
            transaction. The connection stays open if nothing has been sent yet, or
            if the server rejected the data.

        Args:
            table_name (str): The name of the target table.
            elements (Iterable[tuple]): The rows to insert. An iterator must not use
                this connection, for example a cursor of it.
            column_ids (list[int]): 1-based positions in ``SELECT *`` order
                (hidden columns excluded), one per value in a row. When ``None``,
                the n-th value goes to the n-th visible column.
            batch_size (int): Number of rows per batch. With autocommit enabled,
                each batch is committed separately. All rows are one batch if it is
                ``None``, zero or negative.
            tablock (bool): Set the ``TABLOCK`` hint.
            check_constraints (bool): Set the ``CHECK_CONSTRAINTS`` hint.
            fire_triggers (bool): Set the ``FIRE_TRIGGERS`` hint.

        Raises:
            InterfaceError: The connection is closed, or *elements* is a cursor of it.
            TypeError: A row is a dictionary, or a date, datetime or time does not
                match its destination type.
            ValueError: A temporal value is out of range or not a whole minute
                for ``SMALLDATETIME``, or a row has more values than *column_ids*.
            ProgrammingError: The columns of the table cannot be determined.
            _mssql.MSSQLDriverException: A value cannot be converted, for example a
                ``Decimal`` that is not finite or has more than 38 digits.
            _mssql.MSSQLDatabaseException: The server rejected the data.

        .. versionadded:: 2.2.0
        """
        cdef int batch_counter = 0
        cdef _mssql.MSSQLConnection conn = self._conn
        cdef dict column_types = {}
        cdef dict column_scales = {}
        cdef object identity_column_ids = set()
        cdef object column_id
        cdef bint keep_identity = False
        cdef object lookup_name = table_name
        cdef bint found_columns = False

        if isinstance(lookup_name, bytes):
            lookup_name = lookup_name.decode(conn._input_charset or conn.charset or 'utf-8')

        conn.execute_query(_BULK_COPY_COLUMNS_SQL, (lookup_name, int(conn.before_tds_7_3)))
        for column in conn:
            found_columns = True
            column_types[column['position']] = column['type_name']
            column_scales[column['position']] = column['scale']
            if column['is_identity']:
                identity_column_ids.add(column['position'])
        # After an empty result the end of the batch is still unread, and
        # bcp_init() would fail with "results pending".
        while conn.nextresult():
            pass

        if found_columns and isinstance(elements, Sequence):
            _mssql.validate_bcp_dates(elements, column_ids, column_types)

        conn.bcp_init(table_name)
        if not found_columns:
            # The table exists. Without its column types the data could be
            # stored wrong without an error.
            raise ProgrammingError(f"Cannot determine the columns of table {table_name!r}")

        if column_ids is None:
            keep_identity = bool(identity_column_ids)
        else:
            for column_id in column_ids:
                if column_id in identity_column_ids:
                    keep_identity = True
                    break

        if keep_identity:
            conn.bcp_keep_identity()

        # FreeTDS keeps only the hint set last, so set all of them at once.
        hints = b', '.join([hint for hint, enabled in (
            (b'TABLOCK', tablock),
            (b'CHECK_CONSTRAINTS', check_constraints),
            (b'FIRE_TRIGGERS', fire_triggers),
        ) if enabled])
        if hints:
            conn.bcp_hint(<BYTE *><char *>hints, len(hints))

        conn.bcp_active = True
        try:
            for element in elements:
                if isinstance(element, dict):
                    # Iterating over it would send the names of the columns.
                    raise TypeError("A row must be a sequence of values, not a dictionary")
                if batch_counter and batch_counter == batch_size:
                    conn.bcp_batch()
                    batch_counter = 0

                conn.bcp_sendrow(element, column_ids, column_types, column_scales)
                batch_counter += 1
            # Without rows nothing has been started.
            if conn.bcp_open:
                conn.bcp_done()
        finally:
            conn.bcp_active = False
            if conn.bcp_open:
                # An error has interrupted the rows. The server still waits for more,
                # and later queries would get the results of the queries before them.
                self.close()


cdef object _database_error(cls, e, args=None):
    """Return a cls exception with the details and arguments of e."""
    error = cls(*(e.args[0] if args is None else args))
    error.number = e.number
    error.severity = e.severity
    error.state = e.state
    error.server = e.srvname
    error.procedure = e.procname
    error.line = e.line
    error.messages = e.messages
    error.__cause__ = e
    return error


cdef str _NONE_HINT = (
    '\nIf the error is about a parameter that is None: callproc() sends None as text, '
    "which binary parameters do not accept. Use execute('EXEC procedure %s', (None,)) "
    'instead.')

cdef object _transaction_error(what, e):
    """Return an OperationalError with the details of e, if it has them."""
    message = f'{what}: {e.args[0]}'
    if isinstance(e, _mssql.MSSQLDatabaseException):
        return _database_error(OperationalError, e, (message,))
    return OperationalError(message)


##################
## Cursor class ##
##################
cdef class Cursor:
    """A database cursor, used to send queries and fetch their results.

    This is a cursor in terms of the Python DB-API specification. Create
    instances with :meth:`Connection.cursor`, not directly.

    A cursor is a context manager: leaving the ``with`` block closes it. It is
    also an iterator over the rows of the current result set, so you can write
    ``for row in cursor:`` after :meth:`execute`.
    """

    cdef Connection conn
    #: tuple: A description of the columns of the current result set.
    #:
    #: One 7-item tuple per column, as DB-API 2.0 specifies. Only the first two
    #: items, the column name and type code, are filled; the others are ``None``.
    #: ``None`` when the last operation did not return a result set or no
    #: operation was executed yet.
    cdef public tuple description
    cdef int _rownumber
    cdef bool as_dict
    cdef object _returnvalue
    cdef object _proc
    cdef int _arraysize

    property connection:
        """Connection: The connection on which the cursor was created.

        A pymssql extension to the DB-API 2.0.
        """
        def __get__(self):
            return self.conn

    property lastrowid:
        """The identity value of the last inserted row.

        ``None`` if the previous operation did not insert a row into a table with
        an identity column.

        If :attr:`Connection.server_side_params` is true, it is also ``None`` if
        the query runs ``RETURN``, or if another query is run before the rows
        returned by the ``INSERT`` are read.

        A pymssql extension to the DB-API 2.0.

        Raises:
            InterfaceError: The cursor or its connection is closed, or the driver
                failed.
            OperationalError: The server reported an error. Reading the value can
                read the remaining results of the query.
        """
        def __get__(self):
            try:
                return self._source._conn.identity
            except _mssql.MSSQLDatabaseException, e:
                raise _database_error(OperationalError, e)
            except _mssql.MSSQLDriverException, e:
                raise InterfaceError, e.args[0]

    property rowcount:
        """int: The number of rows affected by the last operation.

        For ``SELECT`` statements it is meaningful only after all rows have been
        fetched. After :meth:`executemany` it is -1 unless *batch_size* is 1.
        """
        def __get__(self):
            return self._rownumber

    property returnvalue:
        """The return status of the stored procedure run by :meth:`callproc`.

        ``None`` if the last operation was not :meth:`callproc`. The server sends
        the status after all result sets, so for a procedure that returns rows it is
        ``None`` until :meth:`nextset` has returned ``None``.

        A pymssql extension to the DB-API 2.0.
        """
        def __get__(self):
            return self._returnvalue

    property proc_params:
        """tuple: The parameters of the last :meth:`callproc`, in order.

        Output parameters have the values the procedure returned. The server sends
        them after all result sets, so for a procedure that returns rows they keep
        the values that were passed until :meth:`nextset` has returned ``None``. Do
        not run another query, commit or roll back on the connection before that.
        The attribute itself is ``None`` if the last operation was not
        :meth:`callproc` or if the call failed, except because of a bad decimal
        output parameter; see :meth:`callproc`.

        A pymssql extension to the DB-API 2.0.

        .. versionadded:: 2.4.9
        """
        def __get__(self):
            if self._proc is None:
                return None
            params = self._proc.parameters
            return tuple([params[p] for p in params])

    property rownumber:
        """int: A row counter that iteration over the cursor increments.

        It is the same counter as :attr:`rowcount`. Each row returned by iterating
        over the cursor increments it by one. :meth:`fetchone`, :meth:`fetchmany`
        and :meth:`fetchall` set it to the number of affected rows when they reach
        the end of the result set. :meth:`execute` and :meth:`callproc` set it to
        the number of rows affected so far, and :meth:`nextset` sets it to 0.

        A pymssql extension to the DB-API 2.0.

        Note:
            Despite its name, it is not a reliable 0-based index of the current
            row in the result set.
        """
        def __get__(self):
            return self._rownumber

    property _source:
        """The connection of the cursor; raises InterfaceError if it is closed.

        :meta private:
        """
        def __get__(self):
            if self.conn is None:
                raise InterfaceError('Cursor is closed.')
            return self.conn

    property arraysize:
        """int: The default number of rows :meth:`fetchmany` fetches.

        It defaults to the connection's :attr:`Connection.arraysize`.
        :meth:`fetchmany` updates it when it is called with *size*. Read/write.

        Raises:
            ValueError: The new value is less than 0.
        """
        def __get__(self):
            return self._arraysize

        def __set__(self, value):
            cdef int val = int(value)
            if val < 0:
                raise ValueError("The 'arraysize' attribute must be >= 0.")
            self._arraysize = val

    def __init__(self, conn, as_dict, arraysize=1):
        self.conn = conn
        self.description = None
        self._rownumber = 0
        self._returnvalue = None
        self._proc = None
        self.as_dict = as_dict
        self.arraysize = arraysize

    def __iter__(self):
        """Return the cursor itself, as the iterator protocol requires.

        This and :meth:`__next__` implement the :ref:`Python iterator protocol
        <python:typeiter>`. You most likely will not call them directly, but by
        iterating over the cursor.

        A pymssql extension to the DB-API 2.0.
        """
        return self

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()

    def callproc(self, str procname, parameters=()):
        """Call a stored procedure.

        Wrap a parameter in :class:`output` to bind it as an output parameter.
        After the call the first result set of the procedure, if any, can be
        fetched as after :meth:`execute`. The server sends the values of output
        parameters and the return status after all result sets: when
        :meth:`nextset` has returned ``None``, read them from :attr:`proc_params`
        and :attr:`returnvalue`.

        Args:
            procname (str): The name of the procedure to call.
            parameters (Sequence): The parameters of the procedure, in order.
                Subclasses of the supported types, e.g. :class:`enum.IntEnum`, are
                sent as their base type. An :class:`int` that does not fit in 64 bits
                is sent as ``decimal``. ``None`` is sent as text, which binary
                parameters do not accept; call the procedure with :meth:`execute` then.

        Returns:
            tuple: The input *parameters*, with the values of output parameters
            replaced by the values the procedure returned, if it returned no
            rows.

        Raises:
            InterfaceError: The cursor or its connection is closed, or the driver
                failed, for example because of a parameter of an unsupported type.
                If the value of a decimal output parameter is not a finite number,
                it is ``None`` in :attr:`proc_params`, which has the other values,
                and :attr:`returnvalue` is set.
            DatabaseError: The server reported an error.
            TypeError: A :class:`datetime.time` has a time zone.
            ValueError: SQL Server does not support the UTC offset of a datetime.
        """
        cdef _mssql.MSSQLConnection conn
        cdef bint sent_none = False

        self.description = None
        self._rownumber = 0
        self._returnvalue = None
        self._proc = None
        try:
            conn = self._source._conn
            proc = conn.init_procedure(procname)
            for index, parameter in enumerate(parameters):
                if type(parameter) is output:
                    param_type = parameter.type
                    param_value = parameter.value
                    param_output = True
                else:
                    param_type = type(parameter)
                    param_value = parameter
                    param_output = False

                db_type, bind_value = _mssql.rpc_argument(
                    conn, param_type, param_value, param_output)
                proc.bind(bind_value, db_type, output=param_output)
                if not param_output:
                    # proc_params has the values as they were passed.
                    proc.parameters[index] = param_value
                    sent_none = sent_none or param_value is None

            try:
                self._returnvalue = proc.execute()
            except _mssql.MSSQLDriverException:
                # The status is set only if the output values were read, so one of
                # them is bad. Keep the others and the status.
                if proc._return_status is not None:
                    self._proc = proc
                    self._returnvalue = proc._return_status
                raise
            self.description = self._source._conn.get_header()
            self._rownumber = self._source._conn.rows_affected
        except _mssql.MSSQLDatabaseException, e:
            # The server reports a parameter that it cannot convert with line 0.
            if sent_none and e.number in (206, 257) and e.line == 0:
                raise _database_error(DatabaseError, e, (e.number, e.text + _NONE_HINT))
            raise _database_error(DatabaseError, e)
        except _mssql.MSSQLDriverException, e:
            raise InterfaceError, e.args[0]
        self._proc = proc
        return self.proc_params

    def close(self):
        """Close the cursor.

        The cursor is unusable from this point. The connection stays open.
        """
        self.conn = None
        self._proc = None
        self.description = None

    def execute(self, operation, params=NoParams):
        """Execute a database operation.

        Parameter placeholders in *operation* are replaced with the given values.
        Prefer this to building SQL strings yourself, which invites `SQL injection
        attacks <https://en.wikipedia.org/wiki/SQL_injection>`_. The formatting is
        similar to Python's :ref:`string interpolation operator
        <python:old-string-formatting>`, but since formatting and type conversion
        are handled internally, only the ``%s`` and ``%d`` placeholders are
        supported. Both are equivalent. Keyed placeholders such as ``%(name)s`` are
        supported if *params* is a dict.

        If you call ``execute()`` with one argument, the ``%`` sign loses its
        special meaning, so you can use it as usual in your query, for example
        with the ``LIKE`` operator. See the :doc:`examples </pymssql_examples>`.
        With *params*, placeholders inside string literals, quoted names and
        comments are left alone, so ``LIKE '%summary%'`` works there too.

        The values are quoted and put into the SQL text or, if
        :attr:`Connection.server_side_params` is true, sent separately from it.

        You must call :meth:`Connection.commit` after ``execute()`` or your data
        will not be persisted in the database, unless autocommit is on (see
        :meth:`Connection.autocommit`). This behaviour is required by DB-API; if
        you don't like it, use the :mod:`_mssql` module instead.

        Args:
            operation (str): The SQL to execute.
            params: A single value, a tuple, a dict or ``None``.

        Raises:
            InterfaceError: The cursor or its connection is closed, or the driver
                failed.
            ProgrammingError: The server reported a syntax error, an invalid
                column or object name, an unknown procedure or an identifier that
                could not be bound.
            IntegrityError: A ``NULL``, foreign key or unique constraint was
                violated.
            OperationalError: The server reported another error.
            ColumnsWithoutNamesError: The cursor returns rows as dicts and the
                result has columns without names.
        """
        self.description = None
        self._rownumber = 0
        self._returnvalue = None
        self._proc = None

        try:
            self._source._conn.execute_query(operation, params)
            self.description = self._source._conn.get_header()
            self._rownumber = self._source._conn.rows_affected

            if self.as_dict and self.description:
                columns_without_names = [
                    idx
                    for idx, column_descriptor in enumerate(self.description)
                    if len(column_descriptor[0]) == 0
                ]
                if columns_without_names:
                    raise ColumnsWithoutNamesError(columns_without_names)

        except _mssql.MSSQLDatabaseException, e:
            if e.number in prog_errors:
                raise _database_error(ProgrammingError, e)
            if e.number in integrity_errors:
                raise _database_error(IntegrityError, e)
            raise _database_error(OperationalError, e)
        except _mssql.MSSQLDriverException, e:
            raise InterfaceError, e.args[0]

    def executemany(self, operation, seq_of_parameters, *, batch_size=-1):
        """Execute a database operation once for each set of parameters.

        The operations are sent in batches of *batch_size* queries joined into one
        string. A batch is sent earlier if adding the next query would make the
        string reach :attr:`_mssql.MSSQLConnection.max_query_size` (by default the
        server's batch limit for the connection's packet size).

        If :attr:`Connection.server_side_params` is true, the values are not put into
        the string. The size then includes the values and the declarations of the
        parameters, and a batch has at most 2097 parameters.

        If *operation* is a ``SELECT`` query, all results except the result of the
        last batch are discarded.

        Args:
            operation (str): The SQL to execute; see :meth:`execute` for the
                placeholders.
            seq_of_parameters (Sequence): The parameters for each execution, e.g.
                a list of tuples. Unless *batch_size* is 1 it must support
                :func:`len`.
            batch_size (int): The number of queries sent at a time. ``-1`` (the
                default) means :attr:`arraysize`. With ``1`` every operation is
                run by :meth:`execute` and :attr:`rowcount` is the total number of
                affected rows; otherwise :attr:`rowcount` is -1.

        Raises:
            InterfaceError: The cursor or its connection is closed, or the driver
                failed.
            _mssql.MSSQLDatabaseException: The server reported an error and
                *batch_size* is not 1. With *batch_size* 1 the exceptions of
                :meth:`execute` are raised.
        """
        self.description = None
        self._rownumber = -1
        self._returnvalue = None
        self._proc = None
        if batch_size == -1:
            batch_size = self.arraysize
        if batch_size == 1:
            rownumber = 0
            for params in seq_of_parameters:
                self.execute(operation, params)
                # support correct rowcount across multiple executes
                rownumber += self._rownumber
            self._rownumber = rownumber
        else:
            try:
                self._source._conn.executemany(operation, seq_of_parameters, batch_size)
                self.description = self._source._conn.get_header()
            except _mssql.MSSQLDriverException, e:
                raise InterfaceError, e.args[0]

    def nextset(self):
        """Skip to the next result set.

        Any remaining rows of the current result set are discarded.

        Returns:
            ``1`` if another result set is available, ``None`` otherwise.

        Raises:
            InterfaceError: The cursor or its connection is closed, or the driver
                failed. For a bad decimal output parameter see :meth:`callproc`.
            OperationalError: The server reported an error.
        """
        try:
            if not self._source._conn.nextresult():
                if self._proc is not None:
                    try:
                        status = self._proc.read_outputs()
                    except _mssql.MSSQLDriverException:
                        self._returnvalue = self._proc._return_status
                        raise
                    if status is not None:
                        self._returnvalue = status
                return None
            self._rownumber = 0
            self.description = self._source._conn.get_header()
            return 1

        except _mssql.MSSQLDatabaseException, e:
            raise _database_error(OperationalError, e)
        except _mssql.MSSQLDriverException, e:
            raise InterfaceError, e.args[0]

    cdef getrow(self):
        """
        Helper method used by fetchone and __next__ to fetch and handle
        converting the row if as_dict = True.
        """
        cdef _mssql.MSSQLConnection conn = self._source._conn
        if not self.as_dict:
            return conn.next_row(_mssql.ROW_FORMAT_TUPLE)
        return row2dict(conn.next_row(_mssql.ROW_FORMAT_DICT))

    cdef list getrows(self, Py_ssize_t limit):
        """
        Helper method used by fetchmany and fetchall. Returns at most limit rows,
        or all if it is negative. Fewer rows mean that there are no more.
        """
        cdef _mssql.MSSQLConnection conn = self._source._conn
        if not self.as_dict:
            return conn.fetch_rows(limit, _mssql.ROW_FORMAT_TUPLE)
        return [row2dict(row) for row in conn.fetch_rows(limit, _mssql.ROW_FORMAT_DICT)]

    def fetchone(self):
        """Fetch the next row of the current result set.

        Returns:
            The row as a tuple, or as a dict if the cursor returns rows as dicts
            (see :meth:`Connection.cursor`), or ``None`` if no more rows are
            available.

        Raises:
            OperationalError: The previous ``execute*()`` call did not produce a
                result set, or no call was made yet; or the server reported an
                error.
            InterfaceError: The cursor or its connection is closed, or the driver
                failed.
        """
        if self.description is None:
            raise OperationalError('Statement not executed or executed statement has no resultset')

        try:
            return self.getrow()
        except StopIteration:
            self._rownumber = self._source._conn.rows_affected
            return None
        except _mssql.MSSQLDatabaseException, e:
            raise _database_error(OperationalError, e)
        except _mssql.MSSQLDriverException, e:
            raise InterfaceError, e.args[0]

    def fetchmany(self, size=None):
        """Fetch the next rows of the current result set.

        Args:
            size (int): The number of rows to fetch. When ``None``,
                :attr:`arraysize` is used. Otherwise :attr:`arraysize` is set to
                *size*, so the value is kept for later calls.

        Returns:
            list: Up to *size* rows, as tuples or as dicts if the cursor returns
            rows as dicts. An empty list if no more rows are available.

        Raises:
            OperationalError: The previous ``execute*()`` call did not produce a
                result set, or no call was made yet; or the server reported an
                error.
            InterfaceError: The cursor or its connection is closed, or the driver
                failed.
        """
        cdef Py_ssize_t limit

        if self.description is None:
            raise OperationalError('Statement not executed or executed statement has no resultset')

        if size == None:
            size = self.arraysize
        else:
            self.arraysize = size
        limit = size
        if limit <= 0:
            return []

        try:
            rows = self.getrows(limit)
            if len(rows) < limit:
                self._rownumber = self._source._conn.rows_affected
            return rows
        except _mssql.MSSQLDatabaseException, e:
            raise _database_error(OperationalError, e)
        except _mssql.MSSQLDriverException, e:
            raise InterfaceError, e.args[0]

    def fetchall(self):
        """Fetch all remaining rows of the current result set.

        Returns:
            list: The rows, as tuples or as dicts if the cursor returns rows as
            dicts. An empty list if no more rows are available.

        Raises:
            OperationalError: The previous ``execute*()`` call did not produce a
                result set, or no call was made yet; or the server reported an
                error.
            InterfaceError: The cursor or its connection is closed, or the driver
                failed.
        """
        if self.description is None:
            raise OperationalError('Statement not executed or executed statement has no resultset')

        try:
            rows = self.getrows(-1)
            self._rownumber = self._source._conn.rows_affected
            return rows
        except _mssql.MSSQLDatabaseException, e:
            raise _database_error(OperationalError, e)
        except _mssql.MSSQLDriverException, e:
            raise InterfaceError, e.args[0]

    def __next__(self):
        """Return the next row of the current result set.

        It increments :attr:`rownumber`. See :meth:`__iter__`.

        Raises:
            StopIteration: No more rows are available.
            OperationalError: The server reported an error.
            InterfaceError: The cursor or its connection is closed, or the driver
                failed.
        """
        try:
            row = self.getrow()
            self._rownumber += 1
            return row

        except _mssql.MSSQLDatabaseException, e:
            raise _database_error(OperationalError, e)
        except _mssql.MSSQLDriverException, e:
            raise InterfaceError, e.args[0]

    def setinputsizes(self, sizes=None):
        """
        This method does nothing, as permitted by DB-API specification.
        """
        pass

    def setoutputsize(self, size=None, column=0):
        """
        This method does nothing, as permitted by DB-API specification.
        """
        pass

def connect(server='.', user=None, password=None, database='', timeout=0,
        login_timeout=60, charset='UTF-8', as_dict=False,
        host='', appname=None, port='1433', encryption=None, read_only=False,
        conn_properties=None, autocommit=False, tds_version=None,
        use_datetime2=False,
        arraysize=1, packet_size=None, server_side_params=False,
        convert_charset=True):
    r"""Open a connection to the database.

    In most cases you will want to pass keyword arguments rather than positional
    ones.

    Args:
        server (str): Database host. Ignored when *host* is not empty.
        user (str): Database user to connect as.
        password (str): The user's password.
        database (str): The database to use after connecting. By default SQL Server
            selects the default database of the login.
        timeout (int): Query timeout in seconds; ``0`` (the default) means no
            timeout. It applies to this connection only, see
            :attr:`_mssql.MSSQLConnection.query_timeout`.
        login_timeout (int): Timeout for connection and login in seconds, default
            ``60``. See the warning below.
        charset (str): Character set with which to connect to the database. An
            empty value means ``UTF-8``.
        as_dict (bool): Whether rows are returned as dictionaries instead of
            tuples. You can then access columns by 0-based index or by name. See
            the :doc:`examples </pymssql_examples>`.
        host (str): Database host and instance to connect to. When it is not
            empty it is used instead of *server*. Valid examples are:

            * ``r'.\SQLEXPRESS'`` -- SQLEXPRESS instance on the local machine
              (Windows only)
            * ``r'(local)\SQLEXPRESS'`` -- same as above (Windows only)
            * ``'SQLHOST'`` -- default instance at the default port (Windows only)
            * ``'SQLHOST'`` -- specific instance at a specific port set up in
              ``freetds.conf`` (Linux/\*nix only)
            * ``'SQLHOST,1433'`` -- the given TCP port at the given host
            * ``'SQLHOST:1433'`` -- the same as above
            * ``'SQLHOST,5000'`` -- if you have set up an instance to listen on
              port 5000
            * ``'SQLHOST:5000'`` -- the same as above
            * ``'::1'`` or ``'[::1]:1433'`` -- an IPv6 address; with a port or an
              instance it needs the brackets

            ``'.'`` (the local host) is assumed if neither *host* nor *server* is
            given.
        appname (str): The application name to use for the connection.
        port (str): The TCP port to use to connect to the server.
        encryption (str): Whether to encrypt the connection; supported for
            Microsoft servers. Possible values are ``'off'`` (disable encryption),
            ``'request'`` (encrypt the login if the server supports it),
            ``'require'`` (encrypt everything, or fail to connect) and
            ``'strict'`` (as ``'require'``, but with TDS 8.0 and a checked
            certificate). With ``'request'`` queries and results are **not**
            encrypted, unless the server requires encryption.
            When ``None`` or ``'default'``, the FreeTDS configuration (e.g.
            ``freetds.conf``) applies. If it does not set ``encryption``, FreeTDS
            uses ``'request'`` for TDS 7.1 and later and ``'off'`` otherwise.
            The setting applies to this connection only and does not
            require ``encryption`` in ``freetds.conf``.
            The certificate of the server is **not** checked, even with
            ``'require'``, unless ``ca file`` is set in ``freetds.conf``. With
            ``'strict'`` it is always checked, by default against the CA
            certificates of the system. It must also match the host name, unless
            ``check certificate hostname`` is off in ``freetds.conf``. The whole
            connection is encrypted from its first byte. This needs SQL Server 2022
            or newer; see the :doc:`FAQ </faq>`.
            ``tds version = 8.0`` in ``freetds.conf`` turns on strict encryption
            as well, whatever is given here, even ``'off'``, unless *tds_version*
            is given, which overrides it.
        read_only (bool): Tell the server that only read-only queries will be
            sent. Supported from SQL Server 2012.
        conn_properties (str | Iterable[str]): SQL queries to send to the server
            after the connection is established. For the default value see
            :class:`_mssql.MSSQLConnection`.
        autocommit (bool): Whether to use autocommit mode. When ``False`` (the
            default) a transaction is started right away.
        tds_version (str): TDS protocol version to use, e.g. ``'7.4'``. When
            ``None`` (the default), the version configured in FreeTDS is used.
            ``encryption='strict'`` always uses TDS 8.0. Without it ``'8.0'``
            means ``'7.1'``.
        use_datetime2 (bool): Whether :class:`datetime.datetime` query
            parameters are sent with microseconds, as ``DATETIME2`` accepts,
            instead of milliseconds, as ``DATETIME`` accepts. See
            :class:`_mssql.datetime2`.
            ``DATETIME`` and ``SMALLDATETIME`` do not accept microseconds:
            ``execute()`` then fails for every datetime sent to these types.
            ``callproc()`` always sends the microseconds and does not have this
            problem from TDS 7.3 on.
        packet_size (int): The network packet size to ask the server for, from
            4096 to 32767 bytes. The server may use a smaller one, e.g. about 16 KB
            on an encrypted connection. SQL Server limits a query to 65,535 packets,
            so a larger packet size allows larger queries; see
            :attr:`_mssql.MSSQLConnection.max_query_size`. When ``None`` (the default),
            the size configured in FreeTDS is used, or 4096.
        arraysize (int): The number of rows that
            :meth:`Cursor.fetchmany` fetches at a time by default. See
            :attr:`Connection.arraysize`.
        server_side_params (bool): Whether the parameters of a query are sent
            separately from the SQL text, through ``sp_executesql``, so that the
            server never reads them as SQL. When ``False`` (the default), pymssql
            quotes the values and puts them into the SQL text. It needs TDS 7.2 or
            later. Some queries behave differently with it; see the
            :doc:`examples </pymssql_examples>`. It can be changed later with
            :attr:`Connection.server_side_params`.
        convert_charset (bool): Whether FreeTDS converts text from the character set
            that the server reports. Set it to ``False`` if a Sybase server reports
            another character set than the one the stored text is in, e.g. ``iso_1``
            for KOI8-R text. The server is then not asked for its character set, and
            text is sent and read in *charset*. Give the one of the stored text: with
            the default, ``UTF-8``, reading other text can raise
            ``UnicodeDecodeError``. Characters that *charset* does not have are lost
            or raise an error. Leave it ``True`` (the default) for SQL Server:
            without it ``bulk_copy()`` stores text in ``char``, ``varchar`` and
            ``text`` columns in *charset*, even if their collation uses another one.

    Returns:
        Connection: The new connection.

    Raises:
        OperationalError: The server reported an error while connecting, or the
            first transaction could not be started.
        InterfaceError: The driver failed, e.g. DB-Library could not set up the
            login, the connection failed and the server gave no error message, or
            *server_side_params* is true and the TDS version is below 7.2.
        ValueError: *encryption* is not one of the supported values, or
            *packet_size* is out of range.

    Warning:
        Setting *login_timeout* has a process-wide effect: FreeTDS DB-Library has
        no per-connection login timeout, so concurrent ``connect()`` calls share
        the last value set. *timeout* applies to this connection only (since
        2.4.8).

    .. versionadded:: 2.1.1
        The ability to connect to Azure.

    .. versionadded:: 2.1.1
        The *conn_properties* parameter.

    .. versionadded:: 2.1.1
        The *autocommit* parameter.

    .. versionadded:: 2.1.2
        The *tds_version* parameter.

    .. versionchanged:: 2.2.0
        The default value of the *tds_version* parameter was changed to ``None``.
        In version 2.1.2 its default value was ``'7.1'``.

    .. versionadded:: 2.2.11
        The *encryption* parameter.

    .. versionadded:: 2.3.0
        The *read_only* parameter.

    .. versionadded:: 2.4.9
        The *packet_size* parameter.

    .. versionchanged:: 2.5.1
        *encryption* accepts ``'strict'``.

    .. versionadded:: 2.5.1
        The *server_side_params* parameter.

    .. versionadded:: 2.6.1
        The *convert_charset* parameter.
    """

    # set the login timeout
    try:
        login_timeout = int(login_timeout)
    except ValueError:
        login_timeout = 0

    _mssql.login_timeout = login_timeout

    # default query timeout
    try:
        timeout = int(timeout)
    except ValueError:
        timeout = 0

    if host:
        server = host

    try:
        conn = _mssql.connect(server=server, encryption=encryption,
                              user=user, password=password,
                              charset=charset, database=database,
                              appname=appname, port=port, tds_version=tds_version,
                              read_only=read_only,
                              use_datetime2=use_datetime2,
                              conn_properties=conn_properties,
                              packet_size=packet_size,
                              server_side_params=server_side_params,
                              convert_charset=convert_charset)

    except _mssql.MSSQLDatabaseException, e:
        raise _database_error(OperationalError, e, e.args)

    except _mssql.MSSQLDriverException, e:
        raise InterfaceError(e.args[0])


    if timeout != 0:
        conn.query_timeout = timeout

    return Connection(conn, as_dict, autocommit, arraysize=arraysize)

def get_max_connections():
    """Return the maximum number of simultaneous database connections.

    This is the number of connections DB-Library allows to be open at any given
    time. FreeTDS sets it to 4096 (``TDS_MAX_CONN``) when it is initialized.

    A pymssql extension to the DB-API 2.0.

    Returns:
        int: The current limit.
    """
    return _mssql.get_max_connections()

def set_max_connections(int limit):
    """Set the maximum number of simultaneous database connections.

    This is the number of connections DB-Library allows to be open at any given
    time. The FreeTDS default is 4096 (``TDS_MAX_CONN``).

    A pymssql extension to the DB-API 2.0.

    Args:
        limit (int): The new connection limit.
    """
    _mssql.set_max_connections(limit)

def get_dbversion():
    """Return the version of FreeTDS DB-Library as a string.

    This wraps DB-Library's ``dbversion()`` function, e.g. ``"freetds v1.2.5"``.
    ``get_freetds_version`` is an alias of this function.

    A pymssql extension to the DB-API 2.0.

    Returns:
        str: The DB-Library version string.
    """
    return _mssql.get_dbversion()

#: Alias of :func:`get_dbversion`.
get_freetds_version = get_dbversion

def version_info():
    """Return a string with version information about pymssql, FreeTDS, Python and OS.

    Please include the output of this function when you report bugs.

    A pymssql extension to the DB-API 2.0.

    Example::

        /<path to your python>/python -c "import pymssql; print(pymssql.version_info())"

    Returns:
        str: Several lines of version information.

    .. versionadded:: 2.2.0
    """

    import platform
    import sys
    import io

    output = io.StringIO()
    print("System:", file=output)
    print("platform.system()       :", platform.system(), file=output)
    print("platform.architecture() :", platform.architecture(), file=output)
    if platform.system() != 'Windows':
        print("platform.libc_ver()     :", platform.libc_ver(), file=output)

    print("Python:", file=output)
    print("sys.version             :", sys.version, file=output)

    print("pymssql:", file=output)
    print("VERSION            :", VERSION, file=output)
    print("version            :", __version__, file=output)
    print("full_version       :", __full_version__, file=output)
    print("dbversion          :", get_dbversion(), file=output)

    print("_mssql:", file=output)
    print("VERSION            :", _mssql.VERSION, file=output)
    print("version            :", _mssql.__version__, file=output)
    print("full_version       :", _mssql.__full_version__, file=output)
    print("dbversion          :", _mssql.get_dbversion(), file=output)
    print("login_timeout      :", _mssql.login_timeout, file=output)
    print("min_error_severity :", _mssql.min_error_severity, file=output)
    contents = output.getvalue()
    output.close()
    return contents
