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
from itertools import chain

from pymssql import _mssql
from pymssql._bcp import _batches, _fetch_bcp_columns, _staging_columns, _staging_table
from pymssql cimport _mssql
from cpython cimport bool
from libc.string cimport strlen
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


# Bulk copy hints
cdef char* TABLOCK = "TABLOCK"
cdef char* CHECK_CONSTRAINTS = "CHECK_CONSTRAINTS"
cdef char* FIRE_TRIGGERS = "FIRE_TRIGGERS"

cdef int TABLOCK_LEN = strlen(TABLOCK)
cdef int CHECK_CONSTRAINTS_LEN = strlen(CHECK_CONSTRAINTS)
cdef int FIRE_TRIGGERS_LEN = strlen(FIRE_TRIGGERS)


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
            if self.conn == None:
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

    def __init__(self, conn, as_dict, autocommit, arraysize=1):
        self.conn = conn
        self._autocommit = autocommit
        self.as_dict = as_dict
        self.arraysize = arraysize

        if not autocommit:
            try:
                self._conn.execute_non_query('BEGIN TRAN')
            except Exception, e:
                raise OperationalError('Cannot start transaction: ' + str(e.args[0]))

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
        changes first. Turning it off starts a new transaction.

        A pymssql extension to the DB-API 2.0.

        Args:
            status (bool): ``True`` to turn autocommit on, ``False`` to turn it
                off. Nothing happens if the mode is already set.

        Raises:
            InterfaceError: The connection is closed.
        """

        if status == self._autocommit:
            return

        tran_type = 'ROLLBACK' if status else 'BEGIN'
        self._conn.execute_non_query('%s TRAN' % tran_type)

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
            OperationalError: The transaction could not be committed.
        """

        if self._autocommit == True:
            return

        try:
            self._conn.execute_non_query('COMMIT TRAN')
            self._conn.execute_non_query('BEGIN TRAN')
        except Exception, e:
            raise OperationalError('Cannot commit transaction: ' + str(e.args[0]))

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

        try:
            self._conn.execute_non_query('ROLLBACK TRAN')
        except _mssql.MSSQLException, e:
            # PEP 249 indicates that we have contract with the user that we will
            # always have a transaction in place if autocommit is False.
            # Therefore, it seems logical to ignore this exception since it
            # indicates a situation we shouldn't ever encounter anyway.  However,
            # it can happen when an error is severe enough to cause a
            # "batch-abort".  In that case, SQL Server *implicitly* rolls back
            # the transaction for us (how helpful!).  But there doesn't seem
            # to be any way for us to know if an error is severe enough to cause
            # a batch abort:
            #   http://stackoverflow.com/questions/5877162/why-does-microsoft-sql-server-implicitly-rollback-when-a-create-statement-fails
            #
            # the alternative is to do 'select @@trancount' before each rollback
            # but that is slower and doesn't seem to offer any benefit.
            if 'The ROLLBACK TRANSACTION request has no corresponding BEGIN TRANSACTION' not in str(e):
                raise
        try:
            self._conn.execute_non_query('BEGIN TRAN')
        except Exception, e:
            raise OperationalError('Cannot begin transaction: ' + str(e.args[0]))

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
        ``nvarchar``, ``ntext`` and ``xml`` columns are sent as Unicode. Temporary
        tables (``#t``, ``[#t]``, ``tempdb..#t``) are supported.

        If FreeTDS cannot omit a ``NOT NULL`` column with a default, each batch
        is bulk copied into a temporary table and inserted into the target with
        ``INSERT ... SELECT``. In this case SQL Server checks constraints and
        fires triggers regardless of *check_constraints* and *fire_triggers*.

        :class:`datetime.date` values are sent as ``YYYY-MM-DD`` text. For dates
        before 1753-01-01 in date or time columns, use :meth:`Cursor.execute`
        instead. Character columns such as ``varchar`` accept earlier dates.

        A pymssql extension to the DB-API 2.0.

        Warning:
            Rows are validated as they are sent. With autocommit enabled, a
            conversion error can leave earlier batches committed. The exception
            does not report how many rows were inserted. Check the target table
            before retrying to avoid duplicates.

            A conversion error after rows have been sent can leave the connection
            unusable. Close it and open a new one. Closing the connection rolls
            back any uncommitted work, including earlier batches in the same
            transaction.

        Args:
            table_name (str or bytes): The name of the target table.
            elements (Iterable[tuple]): The rows to insert.
            column_ids (list[int]): The IDs of the target columns, one per value in
                a row; the first column of a table has ID 1. When ``None``, the
                n-th value goes to the n-th column.
            batch_size (int): Number of rows per batch. With autocommit enabled,
                each batch is committed separately.
            tablock (bool): Set the ``TABLOCK`` hint.
            check_constraints (bool): Set the ``CHECK_CONSTRAINTS`` hint.
            fire_triggers (bool): Set the ``FIRE_TRIGGERS`` hint.

        Raises:
            InterfaceError: The connection is closed.
            ValueError: A row has more values than *column_ids*, or a date before
                1753-01-01 targets a date or time column or an unknown column type.
            _mssql.MSSQLDatabaseException: The server rejected the data.

        .. versionadded:: 2.2.0
        """
        cdef _mssql.MSSQLConnection conn = self._conn
        cdef object lookup_name = table_name

        if isinstance(lookup_name, bytes):
            lookup_name = lookup_name.decode(conn._input_charset or conn.charset or 'utf-8')
        columns = _fetch_bcp_columns(conn, lookup_name)
        sent_ids = column_ids
        if sent_ids is None:
            # Infer the supplied positions without losing a generator's first row.
            rows = iter(elements)
            try:
                first = next(rows)
            except StopIteration:
                return
            sent_ids = range(1, len(first) + 1)
            elements = chain((first,), rows)

        ordered = _staging_columns(columns, sent_ids)
        if not ordered:
            self._send_bulk_rows(table_name, elements, column_ids, columns, staging=False,
                                 batch_size=batch_size, tablock=tablock,
                                 check_constraints=check_constraints, fire_triggers=fire_triggers)
            return

        # The stage has only the supplied columns, in input order, and no identity.
        stage_columns = dict(enumerate(ordered, 1))
        stage_ids = list(stage_columns)
        with _staging_table(conn, lookup_name, ordered, tablock) as (stage, insert):
            for batch in _batches(elements, batch_size):
                self._send_bulk_rows(stage, batch, stage_ids, stage_columns, staging=True)
                conn.execute_non_query(insert)
                conn.execute_non_query(f"TRUNCATE TABLE {stage}")

    cdef _send_bulk_rows(self, table_name, elements, column_ids, columns, bint staging,
                         batch_size=0, tablock=False, check_constraints=False, fire_triggers=False):
        cdef int batch_counter = 0
        cdef _mssql.MSSQLConnection conn = self._conn
        cdef object unicode_column_ids = set()
        # Keep the guard if no column metadata is available.
        cdef object temporal_column_ids = set() if columns else None
        cdef bint keep_identity = False
        for column_id, column in columns.items():
            if column.system_type_name in (None, 'date', 'datetime', 'datetime2',
                                           'datetimeoffset', 'smalldatetime', 'time'):
                temporal_column_ids.add(column_id)
            if column.system_type_name in ('nchar', 'ntext', 'nvarchar', 'xml'):
                unicode_column_ids.add(column_id)
            if not staging and column.is_identity and (column_ids is None or column_id in column_ids):
                keep_identity = True

        conn.bcp_init(table_name)

        if keep_identity:
            conn.bcp_keep_identity()

        if tablock:
            conn.bcp_hint(<BYTE*> TABLOCK, TABLOCK_LEN)
        if check_constraints:
            conn.bcp_hint(<BYTE*> CHECK_CONSTRAINTS, CHECK_CONSTRAINTS_LEN)
        if fire_triggers:
            conn.bcp_hint(<BYTE*> FIRE_TRIGGERS, FIRE_TRIGGERS_LEN)

        try:
            for element in elements:
                if batch_size and batch_counter == batch_size:
                    conn.bcp_batch()
                    batch_counter = 0
                if staging and len(element) != len(column_ids):
                    raise ValueError("All rows must match the supplied bulk copy columns")
                conn.bcp_sendrow(element, column_ids, unicode_column_ids, temporal_column_ids)
                batch_counter += 1
        except BaseException:
            # Finish an open stream before issuing cleanup SQL. These rows are
            # safe to flush only because the incomplete stage is never inserted.
            if staging and batch_counter:
                try:
                    conn.bcp_done()
                except _mssql.MSSQLException:
                    pass
            raise
        conn.bcp_done()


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

        A pymssql extension to the DB-API 2.0.
        """
        def __get__(self):
            return self.conn.conn.identity

    property rowcount:
        """int: The number of rows affected by the last operation.

        For ``SELECT`` statements it is meaningful only after all rows have been
        fetched. After :meth:`executemany` it is -1 unless *batch_size* is 1.
        """
        def __get__(self):
            return self._rownumber

    property returnvalue:
        """The return status of the stored procedure run by :meth:`callproc`.

        ``None`` before :meth:`callproc` is called.

        A pymssql extension to the DB-API 2.0.
        """
        def __get__(self):
            return self._returnvalue

    property rownumber:
        """int: A row counter that iteration over the cursor increments.

        It is the same counter as :attr:`rowcount`. Each row returned by iterating
        over the cursor increments it by one. :meth:`fetchone`, :meth:`fetchmany`
        and :meth:`fetchall` set it to the number of affected rows when they reach
        the end of the result set. :meth:`execute` sets it to the number of rows
        affected so far, and :meth:`nextset` sets it to 0.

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
            if self.conn == None:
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
        After the call, :attr:`returnvalue` holds the return status of the
        procedure, and its first result set, if any, can be fetched as after
        :meth:`execute`.

        Args:
            procname (str): The name of the procedure to call.
            parameters (Sequence): The parameters of the procedure, in order.

        Returns:
            tuple: The input *parameters*, with the values of output parameters
            replaced by the values the procedure returned.

        Raises:
            InterfaceError: The cursor or its connection is closed.
            DatabaseError: The server reported an error.
        """
        self._returnvalue = None
        proc = self._source._conn.init_procedure(procname)
        for parameter in parameters:
            if type(parameter) is output:
                param_type = parameter.type
                param_value = parameter.value
                param_output = True
            else:
                param_type = type(parameter)
                param_value = parameter
                param_output = False

            db_type = _mssql.py2db_type(param_type, param_value)
            # A date with no value is declared as DATE, which only exists
            # from TDS 7.3; a date with a value is sent as text.
            if (db_type == _mssql.SQLDATE and param_value is None
                    and self._source._conn.tds_version_tuple is not None
                    and self._source._conn.tds_version_tuple < (7, 3)):
                db_type = _mssql.SQLDATETIME

            proc.bind(param_value, db_type, output=param_output)
        try:
            self._returnvalue = proc.execute()
            self.description = self._source._conn.get_header()
        except _mssql.MSSQLDatabaseException, e:
            raise DatabaseError, e.args[0]
        return tuple([proc.parameters[p] for p in proc.parameters])

    def close(self):
        """Close the cursor.

        The cursor is unusable from this point. The connection stays open.
        """
        self.conn = None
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
                raise ProgrammingError, e.args[0]
            if e.number in integrity_errors:
                raise IntegrityError, e.args[0]
            raise OperationalError, e.args[0]
        except _mssql.MSSQLDriverException, e:
            raise InterfaceError, e.args[0]

    def executemany(self, operation, seq_of_parameters, *, batch_size=-1):
        """Execute a database operation once for each set of parameters.

        The operations are sent in batches of *batch_size* queries joined into one
        string. A batch is sent earlier if adding the next query would make the
        string reach :attr:`_mssql.MSSQLConnection.max_query_size` (by default the
        server's batch limit for the connection's packet size).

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
            InterfaceError: The cursor or its connection is closed.
            _mssql.MSSQLDatabaseException: The server reported an error and
                *batch_size* is not 1. With *batch_size* 1 the exceptions of
                :meth:`execute` are raised.
        """
        self.description = None
        self._rownumber = -1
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
            self._source._conn.executemany(operation, seq_of_parameters, batch_size)
            self.description = self._source._conn.get_header()

    def nextset(self):
        """Skip to the next result set.

        Any remaining rows of the current result set are discarded.

        Returns:
            ``1`` if another result set is available, ``None`` otherwise.

        Raises:
            InterfaceError: The cursor or its connection is closed, or the driver
                failed.
            OperationalError: The server reported an error.
        """
        try:
            if not self._source._conn.nextresult():
                return None
            self._rownumber = 0
            self.description = self._source._conn.get_header()
            return 1

        except _mssql.MSSQLDatabaseException, e:
            raise OperationalError, e.args[0]
        except _mssql.MSSQLDriverException, e:
            raise InterfaceError, e.args[0]

    cdef getrow(self):
        """
        Helper method used by fetchone and fetchmany to fetch and handle
        converting the row if as_dict = True.
        """
        row_format = _mssql.ROW_FORMAT_DICT if self.as_dict else _mssql.ROW_FORMAT_TUPLE
        row = next(self._source._conn.get_iterator(row_format))
        if not self.as_dict:
            return row
        return row2dict(row)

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
            raise OperationalError, e.args[0]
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
        if self.description is None:
            raise OperationalError('Statement not executed or executed statement has no resultset')

        if size == None:
            size = self.arraysize
        else:
            self.arraysize = size

        try:
            rows = []
            for i in xrange(size):
                try:
                    rows.append(self.getrow())
                except StopIteration:
                    self._rownumber = self._source._conn.rows_affected
                    break
            return rows
        except _mssql.MSSQLDatabaseException, e:
            raise OperationalError, e.args[0]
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
            rows = []
            while True:
                try:
                    rows.append(self.getrow())
                except StopIteration:
                    break
            self._rownumber = self._source._conn.rows_affected
            return rows
        except _mssql.MSSQLDatabaseException, e:
            raise OperationalError, e.args[0]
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
            raise OperationalError, e.args[0]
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
        arraysize=1):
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
        charset (str): Character set with which to connect to the database.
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

            ``'.'`` (the local host) is assumed if neither *host* nor *server* is
            given.
        appname (str): The application name to use for the connection.
        port (str): The TCP port to use to connect to the server.
        encryption (str): Whether to encrypt the connection; supported for
            Microsoft servers. Possible values are ``'off'`` (disable encryption),
            ``'request'`` (encrypt if available) and ``'require'`` (allow only
            encrypted connections). ``'default'`` selects the FreeTDS default,
            which is ``'request'`` for TDS 7.1 and later and ``'off'`` otherwise.
            When ``None``, the FreeTDS configuration (e.g. ``freetds.conf``)
            applies. The setting applies to this connection only and does not
            require ``encryption`` in ``freetds.conf``.
        read_only (bool): Tell the server that only read-only queries will be
            sent. Supported from SQL Server 2012.
        conn_properties (str | Iterable[str]): SQL queries to send to the server
            after the connection is established. For the default value see
            :class:`_mssql.MSSQLConnection`.
        autocommit (bool): Whether to use autocommit mode. When ``False`` (the
            default) a transaction is started right away.
        tds_version (str): TDS protocol version to use, e.g. ``'7.4'``. When
            ``None`` (the default), the version configured in FreeTDS is used.
        use_datetime2 (bool): Whether :class:`datetime.datetime` query
            parameters are sent with microseconds, as ``DATETIME2`` accepts,
            instead of milliseconds, as ``DATETIME`` accepts. See
            :class:`_mssql.datetime2`.
        arraysize (int): The number of rows that
            :meth:`Cursor.fetchmany` fetches at a time by default. See
            :attr:`Connection.arraysize`.

    Returns:
        Connection: The new connection.

    Raises:
        OperationalError: The server reported an error while connecting, or the
            first transaction could not be started.
        InterfaceError: The driver failed, e.g. DB-Library could not set up the
            login, or the connection failed and the server gave no error message.
        ValueError: *encryption* is not one of the supported values.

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

    .. versionadded:: 2.2.8
        The *encryption* and *read_only* parameters.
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
                              conn_properties=conn_properties)

    except _mssql.MSSQLDatabaseException, e:
        raise OperationalError(e.args[0])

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
