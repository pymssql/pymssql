# cython: freethreading_compatible=True
# Keep the line above first: Cython ignores directives placed after the docstring.
"""Low-level interface to MS SQL Server over FreeTDS DB-Library.

The :mod:`pymssql` DB-API 2.0 module is built on top of this module.
"""
#
# _mssql.pyx
#
#   Copyright (C) 2003 Joon-cheol Park <jooncheol@gmail.com>
#                 2008 Andrzej Kukula <akukula@gmail.com>
#                 2009-2010 Damien Churchill <damoxc@gmail.com>
#

# cython: language_level=3
# cython: gil_strict
# cython: boundscheck=False
# cython: wraparound=False
# cython: cdivision=True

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
#

cdef int PYMSSQL_DEBUG = 0
cdef int PYMSSQL_DEBUG_ERRORS = 0
cdef enum: PYMSSQL_CHARSETBUFSIZE = 100
cdef enum: PYMSSQL_MSGSIZE = (1024 * 8)

# Limits of a SQL batch sent to the server, used to compute max_query_size.
# SQL Server accepts at most 65535 packets per batch; each packet carries an
# 8-byte header, and a SQL batch starts with a 22-byte ALL_HEADERS block (TDS
# 7.2 and later). Measured on SQL Server 2019 with 4096-byte packets: the
# largest batch accepted is (65535 * (4096 - 8) - 22) bytes, that is
# 133,953,529 UCS-2 characters.
cdef enum: TDS_MAX_PACKETS_PER_BATCH = 65535
cdef enum: TDS_PACKET_HEADER_SIZE = 8
cdef enum: TDS_ALL_HEADERS_SIZE = 22

# Joins the queries of an executemany() batch. The newline ends a "--" comment at
# the end of a query, which would otherwise continue into the next query.
cdef bytes _BATCH_SEPARATOR = b"\n;"

# The NVARCHAR type of the TDS protocol; sybdb.h does not define it.
cdef enum: TDS_NVARCHAR = 231

# SQL Server accepts 2100 parameters per call. sp_executesql uses two of them, for the
# statement and the declarations.
cdef enum: MAX_QUERY_PARAMS = 2098

# Added to a query with an INSERT to get the id. The newline ends a "--" comment.
# Without SET NOCOUNT ON the row count of the query would be that of the last SET. Both
# SET NOCOUNT ON and @__id end with the call.
cdef bytes _CAPTURE_IDENTITY = b"\n;SET NOCOUNT ON;SET @__id=SCOPE_IDENTITY()"
cdef bytes _IDENTITY_DECLARATION = b"@__id numeric(38,0) output"
cdef bytes _DECLARATION_SEPARATOR = b", "

# The type code of UNIQUEIDENTIFIER, not in sybdb.h.
cdef enum: SYBUNIQUE = 36

#: int: Row format of :meth:`MSSQLConnection.get_iterator`: rows are tuples.
ROW_FORMAT_TUPLE = 1
#: int: Row format of :meth:`MSSQLConnection.get_iterator`: rows are dicts keyed
#: by both the 0-based column index and the column name.
ROW_FORMAT_DICT = 2

cdef int _ROW_FORMAT_TUPLE = ROW_FORMAT_TUPLE
cdef int _ROW_FORMAT_DICT = ROW_FORMAT_DICT

# fetch_rows() reads rows in blocks. A block ends after this many rows, or when the
# copied values reach this many bytes.
cdef enum: BLOCK_ROWS = 256
cdef enum: BLOCK_BYTES = 1048576
# A longer value is not copied: it is converted from the row buffer of DB-Library and
# ends the block. From about 32 KB on, copying costs more time than it saves, even when
# several threads fetch.
cdef enum: MAX_COPIED_VALUE = 16384

from collections.abc import Iterable

import inspect
import os
import sys
import socket
import struct
import decimal
import binascii
import codecs
import datetime
import ipaddress
import operator
import re
import uuid

class datetime2(datetime.datetime):
    """A :class:`datetime.datetime` that is sent with ``DATETIME2`` precision.

    When a query parameter is a ``datetime2``, it is quoted with microseconds, as
    ``DATETIME2`` accepts, even if the connection was not opened with
    *use_datetime2*. Plain :class:`datetime.datetime` values are then sent with
    milliseconds, as ``DATETIME`` accepts. It is also available as
    ``pymssql.datetime2``.

    Example:
        >>> conn.execute_non_query('INSERT INTO t (d2) VALUES (%s)',
        ...                        datetime2(2024, 1, 2, 3, 4, 5, 123456))
    """

from .sqlfront cimport *

from libc.math cimport isfinite
from libc.stdio cimport fprintf, snprintf, stderr, FILE
from libc.string cimport strcmp, strlen, strncpy, memcpy, memset

cimport cython
from cpython cimport bool
from cpython.datetime cimport (
    PyDate_Check, PyDate_CheckExact, PyDateTime_Check, PyDateTime_CheckExact,
    PyTime_Check, PyTime_CheckExact, date_day, date_month, date_new, date_year, datetime_day,
    datetime_hour, datetime_microsecond, datetime_minute, datetime_month, datetime_new,
    datetime_second, datetime_tzinfo, datetime_year, import_datetime, time_hour,
    time_microsecond, time_minute, time_new, time_second, time_tzinfo)
from cpython.mem cimport (
    PyMem_Calloc, PyMem_Free, PyMem_Malloc, PyMem_RawFree, PyMem_RawMalloc,
    PyMem_RawRealloc)
from cpython.long cimport PY_LONG_LONG
from cpython.ref cimport Py_INCREF
from cpython.tuple cimport PyTuple_New, PyTuple_SET_ITEM, PyTuple_SetItem
from cpython.unicode cimport (
    PyUnicode_AsUTF8String, PyUnicode_DecodeASCII, PyUnicode_DecodeUTF8)

cdef extern from "version.h":
    const char *PYMSSQL_VERSION
from . import exceptions

import threading


cdef class _NoConnErrorState:
    """Last server/DB-Library message for errors that have no connection.

    Errors raised before a DBPROCESS exists (during dbopen()), or after
    close() has detached the connection, cannot be stored on an
    MSSQLConnection. They are kept here instead, one object per thread (see
    _no_conn_state), so concurrent failing connects do not overwrite each
    other's messages.
    """
    cdef int last_msg_no
    cdef int last_msg_severity
    cdef int last_msg_state
    cdef int last_msg_line
    cdef char *last_msg_str
    cdef char *last_msg_srv
    cdef char *last_msg_proc
    cdef list messages

    def __cinit__(self):
        self.messages = []
        self.last_msg_str = <char *>PyMem_Malloc(PYMSSQL_MSGSIZE)
        self.last_msg_srv = <char *>PyMem_Malloc(PYMSSQL_MSGSIZE)
        self.last_msg_proc = <char *>PyMem_Malloc(PYMSSQL_MSGSIZE)
        if (self.last_msg_str == NULL or self.last_msg_srv == NULL
                or self.last_msg_proc == NULL):
            raise MemoryError()
        self.last_msg_str[0] = 0
        self.last_msg_srv[0] = 0
        self.last_msg_proc[0] = 0

    def __dealloc__(self):
        PyMem_Free(self.last_msg_str)
        PyMem_Free(self.last_msg_srv)
        PyMem_Free(self.last_msg_proc)

    cdef void clear(self):
        # The same fields clr_err() resets for a connection.
        self.last_msg_no = 0
        self.last_msg_severity = 0
        self.last_msg_state = 0
        self.last_msg_line = 0
        self.last_msg_str[0] = 0
        self.last_msg_srv[0] = 0
        self.last_msg_proc[0] = 0
        self.messages = []


# Holds one _NoConnErrorState per thread, created on first use.
cdef object _thread_state = threading.local()


cdef _NoConnErrorState _no_conn_state():
    """Return the calling thread's no-connection error state."""
    cdef _NoConnErrorState state = getattr(_thread_state, 'no_conn_errors', None)
    if state is None:
        state = _NoConnErrorState()
        _thread_state.no_conn_errors = state
        log("_mssql: created no-connection error state for this thread")
    return state

cdef int _row_count = 0

cdef bytes HOSTNAME = socket.gethostname().encode('utf-8')

# Store the 32bit int limit values
cdef int MAX_INT = 2147483647
cdef int MIN_INT = -2147483648
# Python objects: C would compute 10 ** 38 as an int.
cdef object _DECIMAL_LIMIT = 10 ** 38
cdef object MAX_BIGINT = 2 ** 63 - 1
cdef object MIN_BIGINT = -2 ** 63

import_datetime()

# Looked up once, as it is called for every decimal value.
cdef object _Decimal = decimal.Decimal
# Much faster than str.encode('utf-16le'), which looks the codec up for every value.
cdef object _utf_16_le_encode = codecs.utf_16_le_encode

# Column types that BCP takes as UTF-16 text: always, and before TDS 7.3, where
# SQL Server exposes the newer date and time types to BCP as NVARCHAR.
cdef tuple UNICODE_TYPES = ('nchar', 'ntext', 'nvarchar', 'xml')
cdef tuple TDS_7_3_TYPES = ('date', 'time', 'datetime2', 'datetimeoffset')

cdef int SQL_DATETIME_EPOCH = datetime.date(1900, 1, 1).toordinal()
cdef int SQL_DATETIME_MAX_DAY = datetime.date.max.toordinal() - SQL_DATETIME_EPOCH

# Store the module version
#: See :data:`pymssql.__full_version__`.
__full_version__ = PYMSSQL_VERSION.decode('ascii')
#: See :data:`pymssql.__version__`.
__version__ = '.'.join(__full_version__.split('.')[:3])
#: See :data:`pymssql.VERSION`.
#:
#: .. versionadded:: 2.2.0
VERSION = tuple(int(c) if c.isdigit() else c for c in __full_version__.split('.')[:3])

# Singleton for parameterless queries
NoParams = object()

#############################
## DB-API type definitions ##
#############################
STRING = 1
BINARY = 2
NUMBER = 3
DATETIME = 4
DECIMAL = 5

##################
## DB-LIB types ##
##################
# The SQL* names are the public Python API. Use the SYB* C constants in the code
# below: the SQL* ones are Python objects, looked up by name for every comparison.
SQLBINARY = SYBBINARY
SQLBIT = SYBBIT
SQLBITN = SYBBITN
SQLCHAR = SYBCHAR
SQLDATETIME = SYBDATETIME  # 61
SQLDATETIM4 = SYBDATETIME4 # 58
SQLDATETIMN = SYBDATETIMN  # 111
SQLDECIMAL = SYBDECIMAL
SQLFLT4 = SYBREAL
SQLFLT8 = SYBFLT8
SQLFLTN = SYBFLTN
SQLIMAGE = SYBIMAGE
SQLINT1 = SYBINT1
SQLINT2 = SYBINT2
SQLINT4 = SYBINT4
SQLINT8 = SYBINT8
SQLINTN = SYBINTN
SQLMONEY = SYBMONEY
SQLMONEY4 = SYBMONEY4
SQLMONEYN = SYBMONEYN
SQLNUMERIC = SYBNUMERIC
SQLREAL = SYBREAL
SQLTEXT = SYBTEXT
SQLVARBINARY = SYBVARBINARY
SQLVARCHAR = SYBVARCHAR
SQLUUID = SYBUNIQUE

SQLDATE = SYBMSDATE # 40
SQLTIME = SYBMSTIME # 41
SQLDATETIME2 = SYBMSDATETIME2 # 42
SQLDATETIMEOFFSET = SYBMSDATETIMEOFFSET # 43


cdef int _days_since_1900(int year, int month, int day) noexcept nogil:
    """Return the number of days from 1900-01-01 to a date of the Gregorian calendar."""
    if month <= 2:
        year -= 1
        month += 12
    # Counted from March, so that the leap day is the last one of a year.
    return (365 * year + year // 4 - year // 100 + year // 400
            + (153 * (month - 3) + 2) // 5 + day - 307 - 693595)

cdef inline bint _is_date_or_time(object value):
    # The checks that include subclasses are slow, and not needed for the usual types.
    if PyDate_CheckExact(value) or PyDateTime_CheckExact(value):
        return True
    if (value is None or type(value) is unicode or type(value) is int
            or type(value) is float or type(value) is _Decimal or type(value) is bytes
            or type(value) is bool or type(value) is bytearray):
        return False
    return PyDate_Check(value) or PyTime_Check(value)

cdef int _bcp_temporal(object value, object target, int column_id, BYTE **data) except -1:
    """Validate a date, datetime or time, and pack the native value unless data is NULL."""
    cdef bint with_date = PyDateTime_CheckExact(value) or PyDate_Check(value)
    cdef bint with_time = not with_date or PyDateTime_Check(value)
    cdef int days = 0, seconds, ticks, offset = 0
    cdef DBUBIGINT time = 0
    cdef DBDATETIME *dt
    cdef DBDATETIME4 *small
    cdef DBDATETIMEALL *dta

    if not with_date:
        if target != 'time':
            raise TypeError(f"Column {column_id}: datetime.time requires TIME, got {target}")
        if time_tzinfo(value) is not None:
            raise TypeError(f"Column {column_id}: TIME requires a naive time")
    elif not with_time:
        if target != 'date':
            raise TypeError(f"Column {column_id}: datetime.date requires DATE, got {target}")
    else:
        if target not in ('datetime', 'datetime2', 'smalldatetime', 'datetimeoffset'):
            raise TypeError(f"Column {column_id}: cannot bind datetime.datetime to {target}")
        delta = None if datetime_tzinfo(value) is None else value.utcoffset()
        if target == 'datetimeoffset':
            if delta is None:
                raise TypeError(f"Column {column_id}: DATETIMEOFFSET requires an aware datetime")
            if delta.microseconds or delta.seconds % 60 or abs(delta) > datetime.timedelta(hours=14):
                raise ValueError(f"Column {column_id}: offset must be whole minutes within +/-14 hours")
            offset = delta.days * 1440 + delta.seconds // 60
            # TDS stores the UTC date and time separately from the signed offset.
            try:
                value = value.replace(tzinfo=None) - delta
            except OverflowError:
                raise ValueError(f"Column {column_id}: DATETIMEOFFSET outside the UTC range") from None
        elif delta is not None:
            raise TypeError(f"Column {column_id}: {target} requires a naive datetime")

    if with_date:
        days = _days_since_1900(date_year(value), date_month(value), date_day(value))
    if target == 'smalldatetime':
        if not 0 <= days <= 65535:
            raise ValueError(f"Column {column_id}: SMALLDATETIME must be in 1900-01-01..2079-06-06")
        if value.second or value.microsecond:
            raise ValueError(f"Column {column_id}: SMALLDATETIME requires whole minutes")
        if data != NULL:
            small = <DBDATETIME4 *>PyMem_Malloc(sizeof(DBDATETIME4))
            if small == NULL:
                raise MemoryError()
            data[0] = <BYTE *>small
            small.days = days
            small.minutes = value.hour * 60 + value.minute
        return SYBDATETIME4

    if not with_date:
        seconds = time_hour(value) * 3600 + time_minute(value) * 60 + time_second(value)
        time = <DBUBIGINT>seconds * 10000000 + time_microsecond(value) * 10
    elif with_time:
        seconds = datetime_hour(value) * 3600 + datetime_minute(value) * 60 + datetime_second(value)
        if target == 'datetime':
            if value.year < 1753:
                raise ValueError(f"Column {column_id}: DATETIME starts at 1753-01-01")
            ticks = seconds * 300 + (value.microsecond * 300 + 500000) // 1000000
            if ticks == 86400 * 300:
                days += 1
                ticks = 0
                if days > SQL_DATETIME_MAX_DAY:
                    raise ValueError(f"Column {column_id}: DATETIME rounds past 9999-12-31")
            if data != NULL:
                dt = <DBDATETIME *>PyMem_Malloc(sizeof(DBDATETIME))
                if dt == NULL:
                    raise MemoryError()
                data[0] = <BYTE *>dt
                dt.dtdays = days
                dt.dttime = ticks
            return SYBDATETIME
        time = <DBUBIGINT>seconds * 10000000 + datetime_microsecond(value) * 10

    if data != NULL:
        dta = <DBDATETIMEALL *>PyMem_Calloc(1, sizeof(DBDATETIMEALL))
        if dta == NULL:
            raise MemoryError()
        data[0] = <BYTE *>dta
        dta.date = days
        dta.time = time
        dta.time_prec = 7 if with_time else 0
        dta.has_date = with_date
        dta.has_time = with_time
        dta.offset = offset
        dta.has_offset = target == 'datetimeoffset'
    if not with_date:
        return SYBMSTIME
    if not with_time:
        return SYBMSDATE
    return SYBMSDATETIMEOFFSET if target == 'datetimeoffset' else SYBMSDATETIME2


cdef int _rpc_temporal(object value, int dbtype, BYTE **data) except -1:
    """Pack a date or datetime parameter of a stored procedure and return its type.

    The server converts it to the type of the parameter, but unlike text it does not
    depend on SET DATEFORMAT and may have microseconds for DATETIME.
    """
    if dbtype == SYBMSDATE:
        return _bcp_temporal(value, 'date', 0, data)
    if value.utcoffset() is None:
        if dbtype != SYBMSDATETIMEOFFSET:
            return _bcp_temporal(value.replace(tzinfo=None), 'datetime2', 0, data)
        value = value.replace(tzinfo=datetime.timezone.utc)
    try:
        return _bcp_temporal(value, 'datetimeoffset', 0, data)
    except ValueError:
        raise ValueError(f'{value!r} does not fit in DATETIMEOFFSET: the UTC offset must be whole '
                         'minutes within +/-14 hours, and the UTC time in the years 1 to 9999') from None


cdef str _rpc_iso_text(object value):
    """Return a date or datetime as text that does not depend on SET DATEFORMAT."""
    if not isinstance(value, datetime.datetime):
        return f'{value.isoformat()}T00:00:00'
    # DATETIME does not accept microseconds or an offset, so send them only if needed.
    precision = 'microseconds' if value.microsecond % 1000 else 'milliseconds'
    return value.replace(tzinfo=None).isoformat('T', precision) + _format_utcoffset(value)


cdef object _bcp_iso_text(object value, int scale):
    """Format a date, datetime or time checked by _bcp_temporal() for a column of this scale.

    Longer text does not fit in the column, so round to the scale like the server.
    """
    cdef int unit, rest
    if PyTime_Check(value):
        # On the last day, so that a time is not rounded past midnight.
        value = datetime.datetime.combine(datetime.date.max, value)
        return _bcp_iso_text(value, scale)[11:]
    if not isinstance(value, datetime.datetime):
        return value.isoformat()
    offset = value.utcoffset()
    value = datetime.datetime(
        value.year, value.month, value.day, value.hour, value.minute, value.second,
        value.microsecond, None if offset is None else datetime.timezone(offset))
    if scale < 6:
        unit = <int>(10 ** (6 - scale))
        rest = value.microsecond % unit
        value -= datetime.timedelta(microseconds=rest)
        if rest * 2 >= unit:
            try:
                rounded = value + datetime.timedelta(microseconds=unit)
                if offset is not None:
                    rounded.astimezone(datetime.timezone.utc)
                value = rounded
            except OverflowError:
                pass  # The last moment of the range is truncated instead.
    text = value.isoformat(timespec='microseconds')
    return text[:19] + (text[19:26][:scale + 1] if value.microsecond else '') + text[26:]


cdef void validate_bcp_dates(object rows, object column_ids, dict column_types) except *:
    cdef Py_ssize_t idx
    cdef int column_id
    for row in rows:
        for idx, value in enumerate(row):
            if _is_date_or_time(value):
                if column_ids is not None and idx >= len(column_ids):
                    raise ValueError("Too few column IDs provided")
                column_id = idx + 1 if column_ids is None else column_ids[idx]
                _bcp_temporal(value, column_types.get(column_id), column_id, NULL)

####################
## TDS_ENCRYPTION_LEVEL ##
####################

cdef tuple TDS_ENCRYPTION_OPTIONS = ('default', 'off', 'request', 'require', 'strict')

###################
## Type mappings ##
###################

cdef dict DBTYPES = {
    'bool': SYBBITN,
    'str': SYBVARCHAR,
    'unicode': SYBVARCHAR,
    'Decimal': SYBDECIMAL,
    'datetime': SYBDATETIME,
    'date': SYBMSDATE,
    'float': SYBFLT8,
    'bytes': SYBVARBINARY,
    'bytearray': SYBVARBINARY,
    #Dump type for work vith None
    'NoneType': SYBVARCHAR,
}

cpdef int py2db_type(py_type, value) except -1:
    if py_type is bool:
        return SYBBITN
    if py_type is _Decimal:
        return SYBDECIMAL
    # Avoid looking up the name of the most common types.
    if py_type is unicode:
        return SYBVARCHAR
    if py_type is float:
        return SYBFLT8

    # Applications can pass anything to output(). The value may be private, so the error
    # does not show it.
    if not isinstance(py_type, type):
        log("_mssql.py2db_type() did not get a type")
        raise MSSQLDriverException(
            'The first argument of output() must be a Python type, e.g. int, '
            f'not a value of type {type(py_type).__name__}')

    try:
        type_name = 'int' if py_type is int else py_type.__name__

        if type_name == 'int':
            if value is not None and value >= -2147483648 and value <= 2147483647:  # -2^31 - 2^31-1
                return SYBINTN
            else:
                return SYBINT8

        return DBTYPES[type_name]

    except KeyError:
        raise MSSQLDriverException('Unable to determine database type from python %s type' % type_name)

# The types that callproc() accepts, with their subclasses. bool comes before int, and
# datetime before date.
cdef tuple _RPC_TYPES = (
    bool, int, float, decimal.Decimal, uuid.UUID, str, bytes, bytearray,
    datetime.datetime, datetime.date, datetime.time)

cpdef tuple rpc_argument(MSSQLConnection conn, object param_type, object value, bint output):
    """Return the ``SQL*`` type and the value to bind for a parameter of ``callproc()``.

    :meta private:
    """
    cdef int db_type
    if param_type not in _RPC_TYPES:
        for base in _RPC_TYPES:
            if isinstance(param_type, type) and issubclass(param_type, base):
                param_type = base
                break
    # Subclasses can override methods, e.g. encode().
    if isinstance(value, int) and type(value) is not bool:
        value = int.__index__(value)
    else:
        value = _base_value(value) if type(value) is not bytearray else value

    if param_type is uuid.UUID:
        if value is not None and output and not conn.send_uuid_output:
            raise MSSQLDriverException(
                'This version of FreeTDS cannot send the value of a UUID output parameter')
        return SYBUNIQUE, value
    if param_type is datetime.time:
        # TIME only exists from TDS 7.3; before it, a time is sent and received as text.
        return (SYBVARCHAR if value is None and conn.before_tds_7_3 else SYBMSTIME), value
    if param_type is int and type(value) is int and not MIN_BIGINT <= value <= MAX_BIGINT:
        if output:
            raise MSSQLDriverException(
                'The int value of an output parameter must fit in 64 bits; '
                'use output(Decimal, Decimal(value))')
        if not -_DECIMAL_LIMIT < value < _DECIMAL_LIMIT:
            raise MSSQLDriverException(f'An int can have at most {MAX_DECIMAL_DIGITS} digits')
        return SYBDECIMAL, _Decimal(value)

    db_type = py2db_type(param_type, value)
    # A date with no value is declared as DATE, which only exists from TDS 7.3. Before it, a
    # date with a value is sent as text.
    if db_type == SYBMSDATE and value is None and conn.before_tds_7_3:
        db_type = SYBDATETIME
    return db_type, value


#######################
## Exception classes ##
#######################

cdef class MSSQLException(Exception):
    """Base class of the exceptions of the ``_mssql`` module.

    The hierarchy is::

        MSSQLException
        |
        +-- MSSQLDriverException
        |
        +-- MSSQLDatabaseException
    """

cdef class MSSQLDriverException(MSSQLException):
    """Raised when there is a problem within ``_mssql`` itself.

    Examples are insufficient memory for data structures, a failed DB-Library
    call, or an operation on a closed connection.
    """

# Cython's own pickling would drop the fields; __reduce__ keeps them.
@cython.auto_pickle(False)
cdef class MSSQLDatabaseException(MSSQLException):
    """Raised when there is a problem with the database.

    Examples are a query syntax error or an invalid object name. The attributes
    hold the details of the error as *SQL Server* reported it. ``args[0]`` is the
    tuple ``(number, text)``. See the bottom of the :doc:`_mssql examples page
    </_mssql_examples>` for how to use them.
    """

    #: int: The error code, as returned by *SQL Server*.
    cdef readonly int number
    #: int: The severity level, as returned by *SQL Server*. Errors whose
    #: severity is below :data:`min_error_severity` are ignored and do not raise
    #: exceptions.
    cdef readonly int severity
    #: int: The third error code, as returned by *SQL Server*.
    cdef readonly int state
    #: int: The line number in the batch or procedure that caused the error.
    cdef readonly int line
    #: str: The error message, as returned by *SQL Server*.
    cdef readonly str text
    #: str: The name of the server that reported the error.
    cdef readonly str srvname
    #: str: The name of the stored procedure that caused the error, or empty.
    cdef readonly str procname
    #: tuple[ServerMessage]: The errors the server reported for the operation, as
    #: far as they arrived before the rest of it was cancelled.
    #:
    #: .. versionadded:: 2.4.9
    cdef readonly tuple messages

    property message:
        """str: The error message with its details, formatted for display.

        The format is ``SQL Server message <number>, severity <severity>, state
        <state>, procedure <procname>, line <line>:`` followed by a newline and
        :attr:`text`. The procedure part is left out when :attr:`procname` is
        empty.
        """

        def __get__(self):
            if self.procname:
                return 'SQL Server message %d, severity %d, state %d, ' \
                    'procedure %s, line %d:\n%s' % (self.number,
                    self.severity, self.state, self.procname,
                    self.line, self.text)
            else:
                return 'SQL Server message %d, severity %d, state %d, ' \
                    'line %d:\n%s' % (self.number, self.severity,
                    self.state, self.line, self.text)

    def __reduce__(self):
        state = (self.number, self.severity, self.state, self.line, self.text,
                 self.srvname, self.procname, self.messages, self.__dict__ or None)
        return (type(self), self.args, state)

    def __setstate__(self, state):
        (self.number, self.severity, self.state, self.line, self.text,
         self.srvname, self.procname, self.messages, attributes) = state
        if attributes:
            self.__dict__.update(attributes)

# Module attributes for configuring _mssql
#: int: Timeout for connection and login in seconds, default 60.
#:
#: The setting is process-wide: DB-Library has no per-login timeout, so
#: concurrent connects share the last value set. :func:`pymssql.connect` sets it
#: from its *login_timeout* argument.
login_timeout = 60

#: int: Minimum severity of errors at which exceptions are raised. The default
#: value of 6 should be appropriate in most cases.
min_error_severity = 6

#: Internal: the callback set by :func:`set_wait_callback`, or ``None``.
wait_callback = None

def set_wait_callback(a_callable):
    """Set a callback that is called while pymssql waits for the server.

    This lets pymssql work with cooperative multi-tasking systems such as
    gevent. The callback receives one argument: the file descriptor (handle) of
    the network socket connected to the server. Its body should call the API of
    your multi-tasking framework that makes the current greenlet yield the CPU to
    its siblings while there is no incoming data on the socket. See the
    :doc:`pymssql examples </pymssql_examples>` for a concrete example.

    The callback applies to all connections. It is also available as
    ``pymssql.set_wait_callback``.

    A pymssql extension to the DB-API 2.0.

    Args:
        a_callable: The callback, or ``None`` to remove it.

    Example::

        def wait_callback(read_fileno):
            # Yield to other greenlets until read_fileno is readable.
            ...

    .. versionadded:: 2.1.0
    """
    global wait_callback

    wait_callback = a_callable

# Buffer size for large numbers
cdef enum: NUMERIC_BUF_SZ = 45

# The highest precision of a decimal in SQL Server.
cdef enum: MAX_DECIMAL_DIGITS = 38

cdef int _plain_scale(str text):
    """Return the digits after the point of a number, or -1 if it has other characters."""
    cdef Py_UCS4 c
    cdef Py_ssize_t i = 0, point = -1
    for c in text:
        if c == u'.':
            point = i
        elif not (u'0' <= c <= u'9' or c == u'-'):
            return -1
        i += 1
    return 0 if point < 0 else <int>(i - point - 1)

cdef bytes _plain_decimal(value, int *scale):
    """
    Return the text of a Decimal without an exponent, which FreeTDS cannot read, and set
    scale to its number of decimals. A value that SQL Server cannot store exactly raises
    an exception.
    """
    cdef Py_ssize_t digits, point
    if type(value) is _Decimal:
        # Most values have no exponent and few digits.
        text = str(value)
        scale[0] = _plain_scale(text)
        if scale[0] >= 0 and len(text) <= MAX_DECIMAL_DIGITS:
            return text.encode('ascii')
    if value.is_finite():
        # The position of the first digit. Check it first: 1E+999999999 is a long text.
        digits = value.adjusted() + 1
        if not value:
            digits = min(digits, 0)
        if -MAX_DECIMAL_DIGITS < digits <= MAX_DECIMAL_DIGITS:
            # Not format(): a subclass can override it.
            text = _Decimal.__format__(value, 'f')
            point = text.find('.')
            scale[0] = 0 if point < 0 else len(text) - point - 1
            if max(digits, 0) + scale[0] <= MAX_DECIMAL_DIGITS:
                return text.encode('ascii')
    log("_mssql._plain_decimal() value does not fit in a decimal")
    raise MSSQLDriverException(
        f'Decimal value must be a finite number with at most {MAX_DECIMAL_DIGITS} digits')

cdef bytes ensure_bytes(s, encoding='utf-8'):
    if type(s) is unicode:
        return s.encode(encoding)
    try:
        decoded = s.decode(encoding)
        return decoded.encode(encoding)
    except AttributeError:
        return s.encode(encoding)

cdef void log(char * message, ...):
    if PYMSSQL_DEBUG == 1:
        fprintf(stderr, "+++ %s\n", message)


cdef MSSQLConnection _connection_from_dbproc(DBPROCESS *dbproc, const char *caller):
    """Return the MSSQLConnection that owns dbproc, or None.

    MSSQLConnection.__init__ stores a borrowed pointer to itself in the
    DBPROCESS user data after dbopen() succeeds, and close() clears it before
    dbclose(). Messages raised during dbopen(), after close(), or with no
    DBPROCESS at all therefore find no connection. Must be called with the GIL.
    """
    cdef BYTE *userdata = NULL
    cdef const char *found
    # dbgetuserdata(NULL) would report an error through the error handler.
    if dbproc != NULL:
        userdata = dbgetuserdata(dbproc)
    if PYMSSQL_DEBUG == 1:
        found = "found" if userdata != NULL else "none"
        fprintf(stderr, "+++ %s: dbproc = %p, userdata = %p, connection: %s\n",
            caller, <void *>dbproc, <void *>userdata, found)
    if userdata == NULL:
        return None
    return <MSSQLConnection><void *>userdata


# Where a handler records the "last message" fields: a connection's own
# buffers, or the no-connection fallback buffers.
cdef struct _MsgTarget:
    char *msgstr
    char *srv
    char *proc
    int *no
    int *severity
    int *state
    int *line


cdef void _select_msg_target(MSSQLConnection conn, _MsgTarget *target):
    """Point target at conn's message buffers, or at the calling thread's
    no-connection error state if conn is None."""
    cdef _NoConnErrorState state
    if conn is not None:
        target.msgstr = conn.last_msg_str
        target.srv = conn.last_msg_srv
        target.proc = conn.last_msg_proc
        target.no = &conn.last_msg_no
        target.severity = &conn.last_msg_severity
        target.state = &conn.last_msg_state
        target.line = &conn.last_msg_line
    else:
        state = _no_conn_state()
        if PYMSSQL_DEBUG == 1:
            fprintf(stderr, "+++ no connection: using error state of thread %lu\n",
                <unsigned long>threading.get_ident())
        target.msgstr = state.last_msg_str
        target.srv = state.last_msg_srv
        target.proc = state.last_msg_proc
        target.no = &state.last_msg_no
        target.severity = &state.last_msg_severity
        target.state = &state.last_msg_state
        target.line = &state.last_msg_line


###################
## Error Handler ##
###################
cdef int err_handler(DBPROCESS *dbproc, int severity, int dberr, int oserr,
        char *dberrstr, char *oserrstr) noexcept with gil:
    cdef _MsgTarget target
    cdef int _min_error_severity = min_error_severity
    cdef MSSQLConnection conn = None
    cdef bint dbproc_dead = False
    cdef char mssql_message[PYMSSQL_MSGSIZE]

    if severity < _min_error_severity:
        return INT_CANCEL

    if dberrstr == NULL:
        dberrstr = ''
    if oserrstr == NULL:
        oserrstr = ''

    if (PYMSSQL_DEBUG == 1 or PYMSSQL_DEBUG_ERRORS == 1):
        fprintf(stderr, "\n*** err_handler(dbproc = %p, severity = %d,  " \
            "dberr = %d, oserr = %d, dberrstr = '%s',  oserrstr = '%s'); " \
            "DBDEAD(dbproc) = %d\n", <void *>dbproc, severity, dberr,
            oserr, dberrstr, oserrstr, DBDEAD(dbproc));

    # The connection, if any, is stored in the DBPROCESS user data (see
    # _connection_from_dbproc); no global lookup or lock is needed.
    conn = _connection_from_dbproc(dbproc, "err_handler")
    _select_msg_target(conn, &target)

    if (PYMSSQL_DEBUG == 1 or PYMSSQL_DEBUG_ERRORS == 1):
        fprintf(stderr, "*** previous max severity = %d\n\n",
            target.severity[0]);
    if conn is not None and DBDEAD(dbproc):
        dbproc_dead = True

    if dbproc_dead:
        log("+++ [FIX:1018] err_handler: dbproc is dead; killing conn...\n")
        conn.mark_disconnected()

    if severity > target.severity[0]:
        target.severity[0] = severity
        target.no[0] = dberr
        target.state[0] = oserr
        # These may be left from a less severe message of the server.
        target.line[0] = 0
        target.srv[0] = 0
        target.proc[0] = 0

    if oserr != DBNOERR and oserr != 0:
        if severity == EXCOMM:
            snprintf(
                mssql_message, sizeof(mssql_message),
                '%sDB-Lib error message %d, severity %d:\n%s\nNet-Lib error during %s (%d)\n',
                target.msgstr, dberr, severity, dberrstr, oserrstr, oserr)
        else:
            snprintf(
                mssql_message, sizeof(mssql_message),
                '%sDB-Lib error message %d, severity %d:\n%s\nOperating System error during %s (%d)\n',
                target.msgstr, dberr, severity, dberrstr, oserrstr, oserr)
    else:
        snprintf(
            mssql_message, sizeof(mssql_message),
            '%sDB-Lib error message %d, severity %d:\n%s\n',
            target.msgstr, dberr, severity, dberrstr)

    strncpy(target.msgstr, mssql_message, PYMSSQL_MSGSIZE)
    target.msgstr[ PYMSSQL_MSGSIZE - 1 ] = b'\0'

    return INT_CANCEL

#####################
## Message Handler ##
#####################
cdef int msg_handler(DBPROCESS *dbproc, DBINT msgno, int msgstate,
        int severity, char *msgtext, char *srvname, char *procname,
        LINE_T line) noexcept with gil:

    cdef _MsgTarget target
    cdef int _min_error_severity = min_error_severity
    cdef MSSQLConnection conn = None

    if (PYMSSQL_DEBUG == 1):
        fprintf(stderr, "\n+++ msg_handler(dbproc = %p, msgno = %d, " \
            "msgstate = %d, severity = %d, msgtext = '%s', " \
            "srvname = '%s', procname = '%s', line = %d)\n",
            dbproc, msgno, msgstate, severity, msgtext, srvname,
            procname, line);

    conn = _connection_from_dbproc(dbproc, "msg_handler")
    _select_msg_target(conn, &target)

    if (PYMSSQL_DEBUG == 1):
        fprintf(stderr, "+++ previous max severity = %d\n\n",
            target.severity[0])

    if severity >= _min_error_severity:
        # Calculate the maximum severity of all messages in a row
        # Fill the remaining fields as this is going to raise the exception
        if severity > target.severity[0]:
            target.severity[0] = severity
            target.no[0] = msgno
            target.state[0] = msgstate
            target.line[0] = line
            # strncpy() does not terminate a string that fills the buffer.
            strncpy(target.msgstr, msgtext, PYMSSQL_MSGSIZE)
            target.msgstr[PYMSSQL_MSGSIZE - 1] = 0
            strncpy(target.srv, srvname, PYMSSQL_MSGSIZE)
            target.srv[PYMSSQL_MSGSIZE - 1] = 0
            strncpy(target.proc, procname, PYMSSQL_MSGSIZE)
            target.proc[PYMSSQL_MSGSIZE - 1] = 0

        # Do not call Python code here: a pending KeyboardInterrupt would be raised
        # in it and get lost. raise_MSSQLDatabaseException() makes ServerMessage
        # objects.
        messages = conn.messages if conn is not None else _no_conn_state().messages
        messages.append((msgno, severity, msgstate,
                         <bytes>srvname if srvname != NULL else b'',
                         <bytes>procname if procname != NULL else b'',
                         line,
                         <bytes>msgtext if msgtext != NULL else b''))

    # Call the user's handler last: if it raises, the error is recorded already.
    if conn is not None and conn.msghandler is not None:
        if conn.msghandler_takes_number:
            conn.msghandler(msgstate, severity, srvname, procname, line, msgtext,
                            msgno=msgno)
        else:
            conn.msghandler(msgstate, severity, srvname, procname, line, msgtext)

    return INT_CANCEL if severity < _min_error_severity else 0

cdef int db_sqlexec(DBPROCESS *dbproc) except? 0:
    cdef RETCODE rtc

    # The dbsqlsend function sends Transact-SQL statements, stored in the
    # command buffer of the DBPROCESS, to SQL Server.
    #
    # It does not wait for a response. This gives us an opportunity to do other
    # things while waiting for the server response.
    #
    # After dbsqlsend returns SUCCEED, dbsqlok must be called to verify the
    # accuracy of the command batch. Then dbresults can be called to process
    # the results.
    with nogil:
        rtc = dbsqlsend(dbproc)
        if rtc != SUCCEED:
            return rtc

    # If we've reached here, dbsqlsend didn't fail so the query is in progress.

    # Wait for results to come back and return the return code, optionally
    # calling wait_callback first...
    return db_sqlok(dbproc)

cdef int db_sqlok(DBPROCESS *dbproc) except? 0:
    cdef RETCODE rtc

    # If there is a wait callback, call it with the file descriptor we're
    # waiting on.
    # The wait_callback is a good place to do things like yield to another
    # gevent greenlet -- e.g.: gevent.socket.wait_read(read_fileno)
    # Read it once: another thread may remove it between the check and the call.
    callback = wait_callback
    if callback:
        read_fileno = dbiordesc(dbproc)
        callback(read_fileno)

    # dbsqlok following dbsqlsend is the equivalent of dbsqlexec. This function
    # must be called after dbsqlsend returns SUCCEED. When dbsqlok returns,
    # then dbresults can be called to process the results.
    with nogil:
        rtc = dbsqlok(dbproc)

    return rtc

cdef void clr_err(MSSQLConnection conn):
    if conn is not None:
        conn.last_msg_no = 0
        conn.last_msg_severity = 0
        conn.last_msg_state = 0
        conn.last_msg_line = 0
        conn.last_msg_str[0] = 0
        conn.last_msg_srv[0] = 0
        conn.last_msg_proc[0] = 0
        # Called for every row, so do not make a new list without need.
        if conn.messages:
            conn.messages = []
    else:
        _no_conn_state().clear()

cdef RETCODE db_cancel(MSSQLConnection conn):
    cdef RETCODE rtc

    if conn == None:
        return SUCCEED

    if conn.dbproc == NULL:
        return SUCCEED

    # Cancelling reads the rest of the response, with the errors in it.
    conn.restore_error()
    with nogil:
        rtc = dbcancel(conn.dbproc);

    conn.clear_metadata()
    return rtc

##############################
## MSSQL Row Iterator Class ##
##############################
cdef class MSSQLRowIterator:
    """Iterator over the rows of a connection's current result.

    Returned by :meth:`MSSQLConnection.get_iterator` and ``iter(conn)``.

    :meta private:
    """

    def __init__(self, connection, int row_format):
        self.conn = connection
        self.row_format = row_format

    def __iter__(self):
        return self

    def __next__(self):
        assert_connected(self.conn)
        clr_err(self.conn)
        return self.conn.fetch_next_row(1, self.row_format)

##########################
## Block of Result Rows ##
##########################
# The bytes of the value of a DBNUMERIC for each precision; the sign comes before them.
cdef int *_NUMERIC_BYTES = [
    0, 1, 1, 2, 2, 3, 3, 3, 4, 4, 5, 5, 5, 6, 6, 7, 7, 8, 8, 8,
    9, 9, 10, 10, 10, 11, 11, 12, 12, 13, 13, 13, 14, 14, 15, 15, 15, 16, 16]

cdef int _scaled_text(unsigned long long value, int scale, bint negative,
                      char *buf) noexcept nogil:
    """
    Write value / 10**scale as text to the end of a buffer of NUMERIC_BUF_SZ bytes, with
    all decimals. Return the length of the text.
    """
    cdef int digits = 0, pos = NUMERIC_BUF_SZ
    while value != 0 or digits <= scale:
        if digits == scale and digits > 0:
            pos -= 1
            buf[pos] = c'.'
        pos -= 1
        buf[pos] = <char>(c'0' + value % 10)
        value //= 10
        digits += 1
    if negative:
        pos -= 1
        buf[pos] = c'-'
    return NUMERIC_BUF_SZ - pos

cdef int _numeric_text(DBNUMERIC *number, char *buf) noexcept nogil:
    """
    Write a number to the end of a buffer of NUMERIC_BUF_SZ bytes, as dbconvert() does.
    Return the length of the text, or -1 if SQL Server has no such type.
    """
    cdef unsigned long long value = 0, rest
    cdef unsigned int words[4]
    cdef int i, k, size, digits = 0, pos = NUMERIC_BUF_SZ
    if not (1 <= number.precision <= MAX_DECIMAL_DIGITS and number.scale <= number.precision):
        return -1
    size = _NUMERIC_BYTES[number.precision]
    if size <= 8:
        for i in range(1, size + 1):
            value = (value << 8) | number.array[i]
        return _scaled_text(value, number.scale, number.array[0] == 1, buf)

    # 128 bits as four words, the lowest first. MSVC has no 128-bit integer.
    for i in range(4):
        words[i] = 0
    for i in range(size):
        words[i // 4] |= <unsigned int>number.array[size - i] << (8 * (i % 4))
    while digits <= number.scale or words[0] | words[1] | words[2] | words[3]:
        # Divide by 10**9; the remainder is the next nine digits.
        rest = 0
        for i in range(3, -1, -1):
            rest = (rest << 32) | words[i]
            words[i] = <unsigned int>(rest // 1000000000)
            rest %= 1000000000
        for k in range(9):
            if digits > number.scale and rest == 0 and not (
                    words[0] | words[1] | words[2] | words[3]):
                break
            if digits == number.scale and digits > 0:
                pos -= 1
                buf[pos] = c'.'
            pos -= 1
            buf[pos] = <char>(c'0' + rest % 10)
            rest //= 10
            digits += 1
    if number.array[0] == 1:
        pos -= 1
        buf[pos] = c'-'
    return NUMERIC_BUF_SZ - pos

cdef int _money_text(BYTE *data, int dbtype, char *buf) noexcept nogil:
    """Write a MONEY or SMALLMONEY value, which counts 1/10000, like _numeric_text()."""
    cdef long long value
    cdef unsigned long long size
    if dbtype == SYBMONEY4:
        value = (<DBMONEY4 *>data).mny4
    else:
        value = <long long>((<unsigned long long><unsigned int>(<DBMONEY *>data).mnyhigh << 32)
                            | (<DBMONEY *>data).mnylow)
    size = <unsigned long long>value
    if value < 0:
        size = 0 - size  # The smallest value has no positive counterpart.
    return _scaled_text(size, 4, value < 0, buf)

cdef class _RowBlock:
    """Copies of rows, made without the GIL and converted to Python objects later."""

    def __cinit__(self, Py_ssize_t max_rows, int num_columns):
        self.num_columns = num_columns
        self.max_rows = max_rows
        self.rtc = REG_ROW
        self.capacity = 4096
        self.cells = <_Cell *>PyMem_RawMalloc(max_rows * num_columns * sizeof(_Cell))
        self.values = <char *>PyMem_RawMalloc(self.capacity)
        if self.cells == NULL or self.values == NULL:
            raise MemoryError()

    def __dealloc__(self):
        PyMem_RawFree(self.cells)
        PyMem_RawFree(self.values)

    cdef void read(self, MSSQLConnection conn, Py_ssize_t max_rows) noexcept nogil:
        """
        Read up to max_rows rows and store the last return code of dbnextrow(). It is
        REG_ROW unless something other than a regular row follows the rows read.
        """
        cdef DBPROCESS *dbproc = conn.dbproc
        cdef _Cell *cell = self.cells
        cdef BYTE *data
        cdef char *values
        cdef size_t used = 0, needed
        cdef int col
        cdef bint last = False

        self.num_rows = 0
        self.next_row = 0
        while self.num_rows < max_rows and used < BLOCK_BYTES and not last:
            self.rtc = dbnextrow(dbproc)
            if self.rtc != REG_ROW:
                break
            # An error arrived together with the row.
            last = conn.last_msg_severity != 0
            for col in range(1, self.num_columns + 1):
                data = dbdata(dbproc, col)
                # The type of a column is the same in all regular rows of a result.
                if self.num_rows == 0:
                    cell.type = dbcoltype(dbproc, col)
                else:
                    cell.type = (cell - self.num_columns).type
                cell.length = dbdatlen(dbproc, col)
                cell.is_null = data == NULL
                cell.in_place = NULL
                cell.offset = used
                if data != NULL:
                    # Aligned for every type.
                    needed = used + ((<size_t>cell.length + 15) & ~(<size_t>15))
                    if needed > self.capacity and cell.length <= MAX_COPIED_VALUE:
                        values = <char *>PyMem_RawRealloc(self.values, needed * 2)
                        if values != NULL:
                            self.values = values
                            self.capacity = needed * 2
                    if needed > self.capacity or cell.length > MAX_COPIED_VALUE:
                        # Not copied: too long or no memory. It stays valid until the
                        # next dbnextrow().
                        cell.in_place = data
                        last = True
                    else:
                        memcpy(self.values + used, data, cell.length)
                        used = needed
                cell += 1
            self.num_rows += 1

    cdef convert(self, MSSQLConnection conn, int row_format, list rows, Py_ssize_t limit):
        """
        Append the next rows to a list until it has limit rows, unless that is negative.
        They have the same form as from MSSQLConnection.get_row(). A row with a value
        that cannot be converted is skipped by the next call.
        """
        cdef _Cell *cell = self.cells + self.next_row * self.num_columns
        cdef BYTE *data
        cdef int col
        cdef tuple trecord
        cdef dict drecord

        while self.next_row < self.num_rows and (limit < 0 or len(rows) < limit):
            self.next_row += 1
            if row_format == _ROW_FORMAT_TUPLE:
                trecord = PyTuple_New(self.num_columns)
            else:
                drecord = {}
            for col in range(self.num_columns):
                if cell.is_null:
                    value = None
                else:
                    data = cell.in_place
                    if data == NULL:
                        data = <BYTE *>self.values + cell.offset
                    value = conn.convert_db_value(data, cell.type, cell.length)
                cell += 1
                if row_format == _ROW_FORMAT_TUPLE:
                    Py_INCREF(value)
                    PyTuple_SET_ITEM(trecord, col, value)
                else:
                    drecord[col] = value
                    name = conn.column_names[col]
                    if name:
                        drecord[name] = value
            rows.append(trecord if row_format == _ROW_FORMAT_TUPLE else drecord)

############################
## MSSQL Connection Class ##
############################
cdef class MSSQLConnection:
    r"""A connection to an MS SQL Server database.

    You make queries and obtain results through it. Create it with
    :func:`_mssql.connect` or directly; both accept the arguments below. You can
    use keyword arguments instead of positional arguments.

    A connection is a context manager: leaving the ``with`` block closes it.
    Iterating over it yields the rows of the current result as dicts.

    Args:
        server (str): Database server and instance to connect to. Valid examples
            are:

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
        user (str): Database user to connect as.
        password (str): The user's password.
        charset (str): Character set name to set for the connection. An empty
            value means ``UTF-8``.
        database (str): The database to use after connecting. By default SQL Server
            selects the default database of the login.
        appname (str): The application name to use for the connection. Defaults
            to ``"pymssql=<version>"``.
        port (str): The TCP port to use to connect to the server. It is added to
            *server* unless *server* has a port or an instance name.
        tds_version (str): TDS protocol version to ask for: ``'4.2'``, ``'7.0'``,
            ``'7.1'``, ``'7.2'``, ``'7.3'`` or ``'7.4'`` (``'8.0'`` means
            ``'7.1'``, unless *encryption* is ``'strict'``). When ``None`` (the
            default), the version configured in FreeTDS is used.
            ``encryption='strict'`` always uses TDS 8.0, whatever version is given
            here.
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
        use_datetime2 (bool): Whether :class:`datetime.datetime` query
            parameters are sent with microseconds, as ``DATETIME2`` accepts,
            instead of milliseconds, as ``DATETIME`` accepts. See
            :class:`datetime2`.
            ``DATETIME`` and ``SMALLDATETIME`` do not accept microseconds:
            ``execute()`` then fails for every datetime sent to these types.
            ``callproc()`` always sends the microseconds and does not have this
            problem from TDS 7.3 on.
        conn_properties (str | Iterable[str]): SQL queries to send to the server
            after the connection is established. An iterable is joined with
            spaces. When ``None``, the default is:

            .. code-block:: sql

                SET ARITHABORT ON;
                SET CONCAT_NULL_YIELDS_NULL ON;
                SET ANSI_NULLS ON;
                SET ANSI_NULL_DFLT_ON ON;
                SET ANSI_PADDING ON;
                SET ANSI_WARNINGS ON;
                SET ANSI_NULL_DFLT_ON ON;
                SET CURSOR_CLOSE_ON_COMMIT ON;
                SET QUOTED_IDENTIFIER ON;
                SET TEXTSIZE 2147483647;
        packet_size (int): The network packet size to ask the server for, from
            4096 to 32767 bytes. The server may use a smaller one, e.g. about 16 KB
            on an encrypted connection. SQL Server limits a query to 65,535 packets,
            so a larger packet size allows larger queries; see
            :attr:`max_query_size`. When ``None`` (the default), the
            size configured in FreeTDS is used, or 4096.
        server_side_params (bool): Whether the parameters of a query are sent
            separately from the SQL text, through ``sp_executesql``, so that the
            server never reads them as SQL. When ``False`` (the default), pymssql
            quotes the values and puts them into the SQL text. It needs TDS 7.2 or
            later. See :attr:`MSSQLConnection.server_side_params`.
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

    Raises:
        ValueError: *encryption* is not one of the supported values.
        ValueError: *charset* is 100 bytes or longer in UTF-8.
        ValueError: *packet_size* is out of range.
        MSSQLException: *tds_version* is not recognized.
        MSSQLDatabaseException: The server reported an error while connecting.
        MSSQLDriverException: DB-Library failed, e.g. it could not set up the
            login or the connection properties, or the connection failed and the
            server gave no error message, or *server_side_params* is
            true and the TDS version is below 7.2.

    .. versionadded:: 2.1.1
        The *conn_properties* parameter.

    .. versionchanged:: 2.1.1
        Before 2.1.1, the initialization queries now specified by
        *conn_properties* were not customizable and were hard-coded to the
        default shown above.

    .. versionadded:: 2.1.1
        The ability to connect to Azure.

    .. versionchanged:: 2.2.0
        The default value of the *tds_version* parameter was changed to ``None``.
        Between versions 2.0.0 and 2.1.2 its default value was ``'7.1'``.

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

    property charset:
        """str: The character set name used to exchange data with FreeTDS, or ``None``.

        This is ``UTF-8``, or the one passed to the constructor if *convert_charset*
        is false or FreeTDS is not able to convert data to the encoding of the
        columns.
        """

        def __get__(self):
            if strlen(self._charset):
                return self._charset.decode('ascii')
            return None

    property connected:
        """bool: ``True`` if the connection to a database is open."""

        def __get__(self):
            return self._connected

    property identity:
        """The identity value of the last inserted row.

        ``None`` if the previous operation did not insert a row into a table with
        an identity column. Reading it runs ``SELECT SCOPE_IDENTITY()``, which
        discards any pending results.

        After an ``INSERT`` with :attr:`server_side_params` the server has already
        sent the value with the results, so reading it runs no query. It still
        discards any pending results.

        Example:
            >>> conn.execute_non_query("INSERT INTO persons (name) VALUES ('John')")
            >>> print(f"Last inserted row has ID = {conn.identity}")
            Last inserted row has ID = 178
        """

        def __get__(self):
            assert_connected(self)
            if not self._identity_by_rpc:
                return self.execute_scalar('SELECT SCOPE_IDENTITY()')
            # The server sends the id after all results. nextresult() returns None
            # also when it never comes, e.g. after an error that ended the call.
            while self._identity_pending and self._identity_request == self.request_count:
                if self.nextresult() is None:
                    break
            self.save_identity()
            return self._identity

    property query_timeout:
        """int: Query timeout in seconds.

        The default, 0, means to wait for results indefinitely. Setting this
        property affects only this connection; setting it to 0 removes the
        connection's timeout.

        Raises:
            ValueError: The new value is less than 0.
            MSSQLDriverException: The connection is closed, or setting the
                timeout failed.

        .. versionchanged:: 2.4.8
            The timeout applies to this connection only; it used to affect all
            connections in the process.
        """
        def __get__(self):
            return self._query_timeout

        def __set__(self, value):
            cdef int val = int(value)
            cdef RETCODE rtc
            cdef bytes val_bytes
            cdef const char *via
            if val < 0:
                raise ValueError("The 'query_timeout' attribute must be >= 0.")

            if self.dbproc == NULL:
                log("_mssql.MSSQLConnection.query_timeout: no DBPROCESS, not setting")
                raise MSSQLDriverException(
                    "Cannot set query_timeout: the connection is not open.")

            # Set the timeout on this DBPROCESS only. dbsetopt(DBSETTIME)
            # rejects values <= 0, so "no timeout" clears the option instead;
            # the connection then uses the application-wide value, which
            # pymssql leaves at 0 (it never calls dbsettime()).
            if val > 0:
                via = "dbsetopt"
                val_bytes = str(val).encode('ascii')
                rtc = dbsetopt(self.dbproc, DBSETTIME, val_bytes, 0)
            else:
                via = "dbclropt"
                rtc = dbclropt(self.dbproc, DBSETTIME, NULL)

            if PYMSSQL_DEBUG == 1:
                fprintf(stderr, "+++ query_timeout: dbproc=%p set %d via %s -> %d\n",
                    <void *>self.dbproc, val, via, rtc)
            if rtc == FAIL:
                log("_mssql.MSSQLConnection.query_timeout: setting the timeout failed")
            check_and_raise(rtc, self)
            if rtc == FAIL:
                # check_and_raise() raises only when a handler recorded an
                # error; do not report success for a timeout that was not set.
                raise MSSQLDriverException("Setting query_timeout failed.")

            # if all is fine then set our attribute
            self._query_timeout = val

    property server_side_params:
        """bool: Whether query parameters are sent separately from the SQL text.

        If true, queries with parameters run through ``sp_executesql``. If false,
        pymssql quotes the values and puts them into the SQL text. It applies to
        the queries sent after it is set. Read/write.

        Raises:
            MSSQLDriverException: It is set to true on a connection that is closed or
                uses a TDS version below 7.2.

        .. versionadded:: 2.5.1
        """

        def __get__(self):
            return self._server_side_params

        def __set__(self, value):
            if value:
                assert_connected(self)
                # Long strings need nvarchar(max), which came with TDS 7.2.
                if 0 < self.dbtds_version < 10:
                    raise MSSQLDriverException(
                        "server_side_params needs TDS 7.2 or later, but the "
                        f"connection uses TDS {self.tds_version}")
            self._server_side_params = bool(value)
            log("_mssql.MSSQLConnection.server_side_params was set")

    property max_query_size:
        """int: The maximum size in bytes of a batch sent by :meth:`executemany`.

        :meth:`executemany` sends a batch earlier if adding the next query would
        make it reach this size; the size is that of the formatted SQL in the
        client character set. If :attr:`server_side_params` is true, it is that of
        the SQL, the declarations of the parameters and their values.

        After connecting it is the server's batch limit for the negotiated packet
        size, ``(65535 * (packet size - 8) - 22) / 2`` characters (133,953,529 for
        4096-byte packets); 127 MiB before connecting or if the packet size is
        unknown. Read/write.
        """
        def __get__(self):
            return self._max_query_size

        def __set__(self, value):
            self._max_query_size = value

    property rows_affected:
        """int: The number of rows affected by the last query.

        For ``SELECT`` statements this value is only meaningful after reading all
        rows.
        """

        def __get__(self):
            return self._rows_affected

    property tds_version:
        """float: The TDS version used by this connection.

        One of ``4.2``, ``5.0``, ``7.0``, ``7.1``, ``7.2``, ``7.3``, ``7.4``,
        ``8.0``, or ``None`` if no TDS version could be detected.

        .. versionchanged:: 2.1.3
            ``7.3`` was added as a possible value.

        .. versionchanged:: 2.1.4
            For correctness and consistency the value used to indicate TDS 7.1
            changed from ``8.0`` to ``7.1``.

        .. versionchanged:: 2.5.1
            ``8.0`` was added again, now for the real TDS 8.0 of strict
            encryption.
        """
        def __get__(self):
            cdef int version = self.dbtds_version
            if version == 13:
                return 8.0
            elif version == 12:
                return 7.4
            elif version == 11:
                return 7.3
            elif version == 10:
                return 7.2
            elif version == 9:
                return 7.1
            elif version == 8:
                return 7.0
            elif version == 6:
                return 5.0
            elif version == 4:
                return 4.2
            return None

    property tds_version_tuple:
        """tuple: The TDS version used by this connection, as a tuple.

        The tuple form is easier to parse and compare in code. One of ``(4, 2)``,
        ``(5, 0)``, ``(7, 0)``, ``(7, 1)``, ``(7, 2)``, ``(7, 3)``, ``(7, 4)``,
        ``(8, 0)``, or ``None`` if no TDS version could be detected.

        .. versionadded:: 2.2.0

        .. versionchanged:: 2.5.1
            ``(8, 0)`` was added.
        """
        def __get__(self):
            cdef int version = self.dbtds_version
            if version == 13:
                return (8, 0)
            elif version == 12:
                return (7, 4)
            elif version == 11:
                return (7, 3)
            elif version == 10:
                return (7, 2)
            elif version == 9:
                return (7, 1)
            elif version == 8:
                return (7, 0)
            elif version == 6:
                return (5, 0)
            elif version == 4:
                return (4, 2)
            return None

    def __cinit__(self):
        log("_mssql.MSSQLConnection.__cinit__()")
        self._connected = 0
        self._charset = <char *>PyMem_Malloc(PYMSSQL_CHARSETBUFSIZE)
        self._charset[0] = <char>0
        self._max_query_size = 127*1024*1024
        self.use_datetime2 = False
        self.encode_utf16 = True
        self.send_uuid_output = False
        self._input_charset = None
        self.last_msg_str = <char *>PyMem_Malloc(PYMSSQL_MSGSIZE)
        self.last_msg_str[0] = <char>0
        self.last_msg_srv = <char *>PyMem_Malloc(PYMSSQL_MSGSIZE)
        self.last_msg_srv[0] = <char>0
        self.last_msg_proc = <char *>PyMem_Malloc(PYMSSQL_MSGSIZE)
        self.last_msg_proc[0] = <char>0
        self.column_names = None
        self.column_types = None
        self.messages = []

    def __init__(self, server="localhost", user=None, password=None,
                        charset='UTF-8', database='', appname=None, port='1433',
                        tds_version=None, encryption=None, read_only=False,
                        use_datetime2=False,
                        conn_properties=None, packet_size=None,
                        server_side_params=False, convert_charset=True):
        log("_mssql.MSSQLConnection.__init__()")

        cdef LOGINREC *login
        cdef RETCODE rtc
        cdef bytes encryption_bytes
        cdef bytes appname_bytes, charset_bytes, user_bytes, password_bytes
        cdef bytes dbname_bytes
        cdef char *appname_cstr
        cdef char *_charset
        cdef char *user_cstr
        cdef char *password_cstr
        cdef char *dbname_cstr
        cdef int negotiated_size

        self.use_datetime2 = use_datetime2
        self.encode_utf16 = True
        self.send_uuid_output = False
        self._input_charset = None

        if encryption is not None:
            if encryption not in TDS_ENCRYPTION_OPTIONS:
                raise ValueError(f"'encryption' option should be one of {TDS_ENCRYPTION_OPTIONS} or None.")
            encryption_bytes = encryption.encode('ascii')

        charset = charset or 'UTF-8'
        # The name is copied into a buffer of PYMSSQL_CHARSETBUFSIZE bytes,
        # including its terminating NUL. No character set has a longer name.
        if len(charset.encode('utf-8')) >= PYMSSQL_CHARSETBUFSIZE:
            raise ValueError(
                f"'charset' must be shorter than {PYMSSQL_CHARSETBUFSIZE} bytes.")

        if packet_size is not None:
            packet_size = operator.index(packet_size)
            if not 4096 <= packet_size <= 32767:
                raise ValueError(
                    "'packet_size' should be from 4096 to 32767 or None, "
                    f"got {packet_size}.")

        # support MS methods of connecting locally
        instance = ""
        if "\\" in server:
            server, instance = server.split("\\")

        if server in (".", "(local)"):
            server = "localhost"

        server = server + "\\" + instance if instance else server

        # add the port to the server string if it doesn't have one already and
        # if we are not using an instance
        if not instance:
            server = _add_port(server, port)

        cdef bytes server_bytes = server.encode('utf-8')
        cdef char *server_cstr = server_bytes

        login = dblogin()
        if login == NULL:
            raise MSSQLDriverException("dblogin() failed")

        # Free the login record also when something below raises.
        try:
            appname = appname or "pymssql=%s" % __full_version__
            appname_bytes = appname.encode('utf-8')
            appname_cstr = appname_bytes
            DBSETLAPP(login, appname_cstr)

            if tds_version is not None:
                DBSETLVERSION(login, _tds_ver_str_to_constant(tds_version))

            # FreeTDS has no name for its default: it applies if nothing is set.
            if encryption is not None and encryption != 'default':
                log("applying requested FreeTDS encryption level\n")
                if DBSETLENCRYPTION(login, encryption_bytes) != SUCCEED:
                    log("failed to apply FreeTDS encryption level\n")
                    raise MSSQLDriverException("DBSETLENCRYPTION() failed")

            # Let FreeTDS convert to the encoding of the columns, if supported.
            # Without it a Sybase server does not report its character set, and
            # FreeTDS passes the text through unchanged (#1051).
            if DBSETLCHARCONV(login, 1 if convert_charset else 0) == SUCCEED:
                self.encode_utf16 = not convert_charset
                # There is no way to ask FreeTDS if dbrpcparam() accepts
                # uniqueidentifier values, but releases supporting this option
                # have also the fix for it.
                self.send_uuid_output = True

            # Set the character set name. Without one FreeTDS would use the one of
            # freetds.conf or the locale, which the strings below are not encoded in.
            if not self.encode_utf16:
                # FreeTDS can convert only what the client character set can
                # represent, so always use UTF-8. The requested one is still
                # used to decode bytes passed by the application.
                if charset.upper() != 'UTF-8':
                    # Nothing below uses the requested one, so check it here.
                    codecs.lookup(charset)
                    self._input_charset = charset
                charset = 'UTF-8'
            charset_bytes = charset.encode('utf-8')
            _charset = charset_bytes
            strncpy(self._charset, _charset, PYMSSQL_CHARSETBUFSIZE)
            self._charset[PYMSSQL_CHARSETBUFSIZE - 1] = 0
            self._charset_is_utf8 = codecs.lookup(charset).name == 'utf-8'
            DBSETLCHARSET(login, self._charset)

            # FreeTDS converts the user name and password from the client
            # character set, so encode them in it (#626).
            if user is not None:
                user_bytes = user.encode(charset)
                user_cstr = user_bytes
                DBSETLUSER(login, user_cstr)

            if password is not None:
                password_bytes = password.encode(charset)
                password_cstr = password_bytes
                DBSETLPWD(login, password_cstr)

            # For Python 3, we need to convert unicode to byte strings
            # Put the DB name in the login LOGINREC because it helps with connections to Azure
            if database:
                dbname_bytes = database.encode('utf-8')
                dbname_cstr = dbname_bytes
                DBSETLDBNAME(login, dbname_cstr)

            if packet_size is not None:
                log("_mssql.MSSQLConnection.__init__() -> dbsetlpacket()")
                DBSETLPACKET(login, packet_size)

            if read_only:
                DBSETLREADONLY(login, 1)

            # Set the login timeout
            # XXX: Currently this will set it application wide :-(
            dbsetlogintime(login_timeout)

            # Errors during dbopen() go to this thread's no-connection state;
            # start from a clean state so that a message left there earlier (for
            # example during close()) is not reported as part of this connect.
            clr_err(None)

            # Connect to the server
            with nogil:
                self.dbproc = dbopen(login, server_cstr)
        finally:
            # Can be called immediately after dbopen().
            dbloginfree(login)

        if self.dbproc == NULL:
            log("_mssql.MSSQLConnection.__init__() -> dbopen() returned NULL")
            maybe_raise_MSSQLDatabaseException(None)
            raise MSSQLDriverException("Connection to the database failed for an unknown reason.")

        # Let the error and message handlers find this connection. The
        # pointer is borrowed: this object owns the DBPROCESS, and close()
        # (also called from __dealloc__) clears it before dbclose().
        dbsetuserdata(self.dbproc, <BYTE *><void *>self)
        log("_mssql.MSSQLConnection.__init__() -> attached connection to dbproc user data")

        self._connected = 1
        self.dbtds_version = dbtds(self.dbproc)
        self.before_tds_7_3 = 0 < self.dbtds_version < 11

        # Size executemany() batches to the server's limit for the packet size
        # negotiated at login; keep the default if the size is unknown.
        negotiated_size = dbgetpacket(self.dbproc)
        if negotiated_size > TDS_PACKET_HEADER_SIZE:
            self._max_query_size = <int>((
                <long long>TDS_MAX_PACKETS_PER_BATCH
                * (negotiated_size - TDS_PACKET_HEADER_SIZE)
                - TDS_ALL_HEADERS_SIZE) // 2)
        log("_mssql.MSSQLConnection.__init__() -> packet size %d, max_query_size %d",
            negotiated_size, self._max_query_size)

        cdef bint read_results = conn_properties is None
        if conn_properties is None:
            conn_properties = \
                "SET ARITHABORT ON;"                \
                "SET CONCAT_NULL_YIELDS_NULL ON;"   \
                "SET ANSI_NULLS ON;"                \
                "SET ANSI_NULL_DFLT_ON ON;"         \
                "SET ANSI_PADDING ON;"              \
                "SET ANSI_WARNINGS ON;"             \
                "SET ANSI_NULL_DFLT_ON ON;"         \
                "SET CURSOR_CLOSE_ON_COMMIT ON;"    \
                "SET QUOTED_IDENTIFIER ON;"         \
                "SET TEXTSIZE 2147483647;"  # http://msdn.microsoft.com/en-us/library/aa259190%28v=sql.80%29.aspx
        elif isinstance(conn_properties, Iterable) and not isinstance(conn_properties, str):
            conn_properties = ' '.join(conn_properties)
        cdef bytes conn_props_bytes
        cdef char *conn_props_cstr
        if conn_properties:
            log("_mssql.MSSQLConnection.__init__() -> dbcmd() setting connection values")
            # Set connection properties, some reasonable values are used by
            # default but they can be customized
            conn_props_bytes = conn_properties.encode('utf-8')
            conn_props_cstr = conn_props_bytes
            dbcmd(self.dbproc, conn_props_bytes)

            rtc = db_sqlexec(self.dbproc)
            if (rtc == FAIL):
                raise MSSQLDriverException("Could not set connection properties")
            if read_results:
                # The SET statements return no rows. Reading their results here avoids
                # a cancel request, which waits for the server once more.
                with nogil:
                    while dbresults(self.dbproc) == SUCCEED:
                        pass

        db_cancel(self)
        clr_err(self)

        if server_side_params:
            try:
                self.server_side_params = True
            except MSSQLDriverException:
                self.close()
                raise

        # The login selects the database already.
        if database and strcmp(dbname(self.dbproc), dbname_bytes) != 0:
            self.select_db(database)

    def __dealloc__(self):
        log("_mssql.MSSQLConnection.__dealloc__()")
        self.close()

        PyMem_Free(self._charset)
        PyMem_Free(self.last_msg_str)
        PyMem_Free(self.last_msg_srv)
        PyMem_Free(self.last_msg_proc)

    def __enter__(self):
        """Return the connection itself, for use in a ``with`` statement."""
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        """Close the connection when the ``with`` block is left."""
        self.close()

    def __iter__(self):
        """Return an iterator over the rows of the current result.

        Each row is a dict keyed by both the 0-based column index and the column
        name. Use :meth:`get_iterator` to get rows as tuples.

        Raises:
            MSSQLDriverException: The connection is closed.

        .. versionadded:: 2.1.0
        """
        assert_connected(self)
        clr_err(self)
        return MSSQLRowIterator(self, ROW_FORMAT_DICT)

    cpdef set_msghandler(self, object handler):
        """Set a handler for the messages the server returns on this connection.

        The handler is called for every message, including informational ones
        such as ``PRINT`` output. *msgstate*, *severity* and *line* are integers;
        *srvname*, *procname* and *msgtext* are bytes.

        A handler with one more parameter, named ``msgno``, also gets the message
        number, an integer, as that keyword argument.

        Args:
            handler: A callable with the signature shown below, or ``None`` to
                remove the handler.

        Example::

            def my_msg_handler(msgstate, severity, srvname, procname, line, msgtext):
                # The body of the message handler.
                ...

        .. versionadded:: 2.1.1

        .. versionchanged:: 2.4.9
            The message number is passed to handlers with a *msgno* parameter.
        """
        self.msghandler = handler
        self.msghandler_takes_number = False
        if handler is not None:
            # A failing call would lose the message, so check that the handler
            # really takes the number.
            try:
                signature = inspect.signature(handler)
                parameter = signature.parameters.get('msgno')
                if parameter is not None and parameter.kind in (
                        parameter.POSITIONAL_OR_KEYWORD, parameter.KEYWORD_ONLY):
                    signature.bind(0, 0, b'', b'', 0, b'', msgno=0)
                    self.msghandler_takes_number = True
            except Exception as e:
                # No usable signature, e.g. of some builtins, or no such call.
                if PYMSSQL_DEBUG == 1:
                    print(f"set_msghandler(): msgno is not passed: {e!r}", file=sys.stderr)

    cpdef cancel(self):
        """Cancel all pending results of the last SQL operation.

        It can be called more than once in a row; no exception is raised in this
        case.

        Raises:
            MSSQLDriverException: The connection is closed.
        """
        log("_mssql.MSSQLConnection.cancel()")
        cdef RETCODE rtc

        assert_connected(self)
        self.receive_identity()
        clr_err(self)

        rtc = db_cancel(self)
        check_and_raise(rtc, self)

    cdef void clear_metadata(self):
        log("_mssql.MSSQLConnection.clear_metadata()")
        self.column_names = None
        self.column_types = None
        self.num_columns = 0
        self.last_dbresults = 0
        self.unread = None

    cdef save_error(self):
        """
        Move an error that came after the unread rows to their block. Until those rows
        are returned, it must not be raised by anything else that uses the connection.
        """
        if self.unread is None or self.last_msg_severity == 0:
            return
        log("_mssql.MSSQLConnection.save_error()")
        self.unread.error = (
            self.last_msg_no, self.last_msg_severity, self.last_msg_state,
            self.last_msg_line, <bytes>self.last_msg_str, <bytes>self.last_msg_srv,
            <bytes>self.last_msg_proc, self.messages)
        clr_err(self)

    cdef void restore_error(self):
        """Move the error back, as if it arrived now."""
        cdef bytes text, server, procedure
        if self.unread is None or self.unread.error is None:
            return
        log("_mssql.MSSQLConnection.restore_error()")
        number, severity, state, line, text, server, procedure, messages = self.unread.error
        self.unread.error = None
        self.messages = self.messages + messages
        # Like msg_handler(), keep the most severe error.
        if severity > self.last_msg_severity:
            self.last_msg_no = number
            self.last_msg_severity = severity
            self.last_msg_state = state
            self.last_msg_line = line
            strncpy(self.last_msg_str, text, PYMSSQL_MSGSIZE)
            strncpy(self.last_msg_srv, server, PYMSSQL_MSGSIZE)
            strncpy(self.last_msg_proc, procedure, PYMSSQL_MSGSIZE)

    def close(self):
        """Close the connection and free all memory it uses.

        It can be called more than once in a row; no exception is raised in this
        case.
        """
        log("_mssql.MSSQLConnection.close()")
        if self == None:
            return None

        self.unread = None
        clr_err(self)

        # Close the database connection if we have a valid dbproc pointer
        # This handles both successful connections and failed connections
        # where dbproc was allocated but _connected was never set to 1
        if self.dbproc != NULL:
            # Detach first: handlers fired during logout must not reach an
            # object that may already be in __dealloc__.
            dbsetuserdata(self.dbproc, NULL)
            log("_mssql.MSSQLConnection.close() -> detached connection from dbproc user data")
            with nogil:
                dbclose(self.dbproc)
            self.dbproc = NULL
            self.dbtds_version = 0
            self.before_tds_7_3 = False

        if self._connected:
            self.mark_disconnected()

    def mark_disconnected(self):
        """Mark the connection as closed; used by :meth:`close`.

        :meta private:
        """
        log("_mssql.MSSQLConnection.mark_disconnected()")
        # Do NOT set self.dbproc = NULL here - it's handled in close()
        # after dbclose() is called
        self._connected = 0

    cdef object convert_db_value(self, BYTE *data, int dbtype, int length):
        if PYMSSQL_DEBUG == 1:
            log("_mssql.MSSQLConnection.convert_db_value()")
        cdef char buf[NUMERIC_BUF_SZ] # buffer in which we store text rep of bug nums
        cdef int converted_length
        cdef DBDATEREC2 di

        if (PYMSSQL_DEBUG == 1):
            sys.stderr.write("convert_db_value: dbtype = %d; length = %d\n" % (dbtype, length))

        if dbtype == SYBBIT:
            return True if (<DBBIT *>data)[0] else False

        elif dbtype == SYBINT1:
            return <int>(<DBTINYINT *>data)[0]

        elif dbtype == SYBINT2:
            return <int>(<DBSMALLINT *>data)[0]

        elif dbtype == SYBINT4:
            return <int>(<DBINT *>data)[0]

        elif dbtype == SYBINT8:
            return (<PY_LONG_LONG *>data)[0]

        elif dbtype == SYBREAL:
            return <double>(<DBREAL *>data)[0]

        elif dbtype == SYBFLT8:
            return <double>(<DBFLT8 *>data)[0]

        elif dbtype in (SYBMONEY, SYBMONEY4, SYBNUMERIC, SYBDECIMAL):
            if dbtype in (SYBMONEY, SYBMONEY4):
                converted_length = _money_text(data, dbtype, buf)
            else:
                converted_length = _numeric_text(<DBNUMERIC *>data, buf)
            if converted_length < 0:
                raise MSSQLDriverException(
                    f'Invalid decimal: precision {(<DBNUMERIC *>data).precision}, '
                    f'scale {(<DBNUMERIC *>data).scale}')
            # Decimal() is exact: it does not use the precision of the context.
            return _Decimal(PyUnicode_DecodeASCII(
                buf + NUMERIC_BUF_SZ - converted_length, converted_length, NULL))

        elif dbtype in (SYBDATETIME4, SYBDATETIME, SYBMSDATETIME2):
            dbanydatecrack(self.dbproc, &di, dbtype, data)
            return datetime_new(di.year, di.month, di.day,
                di.hour, di.minute, di.second, di.nanosecond // 1000, None)

        elif dbtype == SYBMSDATETIMEOFFSET:
            dbanydatecrack(self.dbproc, &di, dbtype, data)
            tz = datetime.timezone(datetime.timedelta(minutes=di.tzone))
            return datetime_new(di.year, di.month, di.day,
                di.hour, di.minute, di.second, di.nanosecond // 1000, tz)

        elif dbtype == SYBMSDATE:
            dbanydatecrack(self.dbproc, &di, dbtype, data)
            return date_new(di.year, di.month, di.day)

        elif dbtype == SYBMSTIME:
            dbanydatecrack(self.dbproc, &di, dbtype, data)
            return time_new(di.hour, di.minute, di.second, di.nanosecond // 1000, None)

        elif dbtype in (SYBVARCHAR, SYBCHAR, SYBTEXT):
            if self._charset_is_utf8:
                return PyUnicode_DecodeUTF8(<char *>data, length, NULL)
            if strlen(self._charset):
                return (<char *>data)[:length].decode(self._charset)
            else:
                return (<char *>data)[:length]

        elif dbtype == SYBUNIQUE:
            return uuid.UUID(bytes_le=(<char *>data)[:length])

        else:
            return (<char *>data)[:length]

    cdef int convert_python_value(self, object value, BYTE **dbValue,
            int *dbtype, int *length) except -1:
        log("_mssql.MSSQLConnection.convert_python_value()")
        cdef int *intValue
        cdef DBTINYINT *tinyValue
        cdef DBSMALLINT *smallValue
        cdef double *dblValue
        cdef float *fltValue
        cdef PY_LONG_LONG *longValue
        cdef char *strValue
        cdef char *tmp
        cdef BYTE *binValue
        cdef DBTYPEINFO decimal_type_info
        cdef int scale = 0

        if (PYMSSQL_DEBUG == 1):
            sys.stderr.write("convert_python_value: value = %r; dbtype = %d" % (value, dbtype[0]))

        if value is None:
            dbValue[0] = <BYTE *>NULL
            return 0

        if dbtype[0] in (SYBBIT, SYBBITN):
            # FreeTDS reads a single byte, allocate exactly that so the
            # value is right on big-endian platforms too. Convert through
            # int, as before, so that a non-numeric value such as '0' still
            # raises TypeError instead of being sent as 1.
            tinyValue = <DBTINYINT *>PyMem_Malloc(sizeof(DBTINYINT))
            tinyValue[0] = 1 if <int>value else 0
            dbValue[0] = <BYTE *>tinyValue
            return 0

        if dbtype[0] == SYBINTN:
            dbtype[0] = SYBINT4

        if dbtype[0] == SYBINT1:
            if value > 255:
                raise MSSQLDriverException('value cannot be larger than 255')
            elif value < 0:
                raise MSSQLDriverException('value cannot be smaller than 0')
            tinyValue = <DBTINYINT *>PyMem_Malloc(sizeof(DBTINYINT))
            tinyValue[0] = <DBTINYINT>value
            dbValue[0] = <BYTE *>tinyValue
            return 0

        if dbtype[0] == SYBINT2:
            if value > 32767:
                raise MSSQLDriverException('value cannot be larger than 32767')
            elif value < -32768:
                raise MSSQLDriverException('value cannot be smaller than -32768')
            smallValue = <DBSMALLINT *>PyMem_Malloc(sizeof(DBSMALLINT))
            smallValue[0] = <DBSMALLINT>value
            dbValue[0] = <BYTE *>smallValue
            return 0

        if dbtype[0] == SYBINT4:
            if value > MAX_INT:
                raise MSSQLDriverException('value cannot be larger than %d' % MAX_INT)
            elif value < MIN_INT:
                raise MSSQLDriverException('value cannot be smaller than %d' % MIN_INT)
            intValue = <int *>PyMem_Malloc(sizeof(int))
            intValue[0] = <int>value
            dbValue[0] = <BYTE *><DBINT *>intValue
            return 0

        if dbtype[0] == SYBINT8:
            if not MIN_BIGINT <= value <= MAX_BIGINT:
                raise MSSQLDriverException('value does not fit in 64 bits')
            longValue = <PY_LONG_LONG *>PyMem_Malloc(sizeof(PY_LONG_LONG))
            longValue[0] = <PY_LONG_LONG>value
            dbValue[0] = <BYTE *>longValue
            return 0

        if dbtype[0] == SYBREAL:
            fltValue = <float *>PyMem_Malloc(sizeof(float))
            fltValue[0] = <float>value
            dbValue[0] = <BYTE *><DBREAL *>fltValue
            return 0

        if dbtype[0] == SYBFLT8:
            dblValue = <double *>PyMem_Malloc(sizeof(double))
            dblValue[0] = <double>value
            dbValue[0] = <BYTE *><DBFLT8 *>dblValue
            return 0

        if dbtype[0] in (SYBMSDATE, SYBDATETIME4, SYBDATETIME, SYBMSDATETIME2, SYBMSDATETIMEOFFSET):
            if dbtype[0] == SYBMSDATE:
                # datetime is a subclass of date; binding one here would drop the time.
                if isinstance(value, datetime.datetime) or not isinstance(value, datetime.date):
                    raise TypeError(f'value can only be a datetime.date, got {type(value)}')
            elif not isinstance(value, datetime.datetime):
                raise TypeError(f'value can only be a datetime.datetime, got {type(value)}')
            if not self.before_tds_7_3:
                dbtype[0] = _rpc_temporal(value, dbtype[0], dbValue)
                length[0] = sizeof(DBDATETIMEALL)
                return 0
            value = _rpc_iso_text(value)
            dbtype[0] = SYBCHAR

        if dbtype[0] == SYBMSTIME:
            if not isinstance(value, datetime.time):
                raise TypeError(f'value can only be a datetime.time, got {type(value)}')
            if value.tzinfo is not None:
                raise TypeError('TIME has no time zone: value must be a naive datetime.time')
            if not self.before_tds_7_3:
                dbtype[0] = _bcp_temporal(value, 'time', 0, dbValue)
                length[0] = sizeof(DBDATETIMEALL)
                return 0
            # DATETIME does not accept microseconds, so send them only if needed.
            value = value.isoformat('microseconds' if value.microsecond % 1000 else 'milliseconds')
            value = value.encode(self.charset)
            dbtype[0] = SYBCHAR
            
            # Allocate memory and copy the string value
            strValue = <char *>PyMem_Malloc(len(value) + 1)
            tmp = value
            strncpy(strValue, tmp, len(value) + 1)
            strValue[ len(value) ] = b'\0';
            dbValue[0] = <BYTE *>strValue
            length[0] = len(value)
            return 0

        if dbtype[0] in (SYBNUMERIC, SYBDECIMAL):
            bytes_value = _plain_decimal(value, &scale)
            # There seems to be no harm in setting precision higher than
            # necessary
            decimal_type_info.precision = MAX_DECIMAL_DIGITS
            decimal_type_info.scale = scale

            decValue = <DBDECIMAL *>PyMem_Malloc(sizeof(DBDECIMAL))
            length[0] = dbconvert_ps(
                self.dbproc,
                SYBCHAR,
                bytes_value,
                -1,
                dbtype[0],
                <BYTE *>decValue,
                sizeof(DBDECIMAL),
                &decimal_type_info,
            )
            if length[0] < 0:
                # The memory is not set, so it must not be sent.
                PyMem_Free(decValue)
                log("_mssql.MSSQLConnection.convert_python_value() dbconvert_ps() failed")
                raise MSSQLDriverException(f'Unable to convert decimal {bytes_value.decode("ascii")}')
            dbValue[0] = <BYTE *>decValue

            if (PYMSSQL_DEBUG == 1):
                print("convert_python_value: Converted value to DBDECIMAL with length = %d\n", length[0], file=sys.stderr)
                for i in range(0, 35):
                    print("convert_python_value: dbValue[0][%d] = %d\n", i, dbValue[0][i], file=sys.stderr)

            return 0

        if dbtype[0] in (SYBMONEY, SYBMONEY4, SYBNUMERIC, SYBDECIMAL):
            if type(value) in (int, bytes):
                value = decimal.Decimal(value)

            if type(value) not in (decimal.Decimal, float):
                raise TypeError('value can only be a Decimal')

            value = str(value)
            dbtype[0] = SYBCHAR

        if dbtype[0] in (SYBVARCHAR, SYBCHAR, SYBTEXT):
            # hasattr() is slow, and not needed for the usual types.
            if (type(value) is not unicode and type(value) is not bytes
                    and not hasattr(value, 'startswith')):
                raise TypeError('value must be a string type')

            if self._charset_is_utf8 and type(value) is unicode:
                value = PyUnicode_AsUTF8String(value)
            elif strlen(self._charset) > 0 and type(value) is unicode:
                value = value.encode(self.charset)
            else:
                value = self.input_to_client(value)

            strValue = <char *>_value_buffer(value)
            tmp = value
            memcpy(strValue, tmp, len(value))
            strValue[ len(value) ] = b'\0';
            dbValue[0] = <BYTE *>strValue
            length[0] = len(value)
            return 0

        if dbtype[0] in (SYBBINARY, SYBVARBINARY, SYBIMAGE):
            if not isinstance(value, (bytes,bytearray)):
                raise TypeError('value can only be bytes or bytearray')

            # bcp_bind() needs the extra NUL byte to send an empty value.
            binValue = <BYTE *>_value_buffer(value)
            memcpy(binValue, <char *>value, len(value))
            binValue[ len(value) ] = 0
            length[0] = len(value)
            dbValue[0] = <BYTE *>binValue
            return 0

        if dbtype[0] == SYBUNIQUE:
            if not isinstance(value, uuid.UUID):
                raise TypeError(f'value can only be a uuid.UUID, got {type(value)}')
            binValue = <BYTE *>PyMem_Malloc(16)
            memcpy(binValue, <char *>value.bytes_le, 16)
            length[0] = 16
            dbValue[0] = <BYTE *>binValue
            return 0

        # No conversion was possible so raise an error
        raise MSSQLDriverException(f'Unable to convert value dbtype={dbtype[0]}')

    def cur_db_name(self):
        """Return the name of the current database of the connection.

        Change the current database with :meth:`select_db`.

        Returns:
            str: The database name.

        .. versionadded:: 2.3.10
        """
        log("_mssql.MSSQLConnection.cur_db_name()")
        cdef char* dn = dbname(self.dbproc)
        return dn.decode('UTF-8', 'strict')

    cpdef execute_non_query(self, query_string, params=NoParams):
        """Send a query to the server and discard its results.

        Pending results or rows of a previous command are discarded silently.
        The query may contain placeholders for *params*, as in :meth:`execute_query`.

        This method is useful for ``INSERT``, ``UPDATE``, ``DELETE`` and for Data
        Definition Language commands, i.e. when you need to alter your database
        schema. Afterwards :attr:`rows_affected` holds the number of rows affected
        by the last SQL command.

        If :attr:`server_side_params` is true, a query with parameters is not
        cancelled after its first result: all rows of a ``SELECT`` are read and
        discarded, which takes time if there are many.

        Args:
            query_string (str): The SQL to execute.
            params: A single value, a tuple or a dict of parameters.

        Raises:
            MSSQLDatabaseException: The server reported an error.
            MSSQLDriverException: The connection is closed.
        """
        log("_mssql.MSSQLConnection.execute_non_query() BEGIN")
        cdef RETCODE rtc

        self.format_and_run_query(query_string, params)

        with nogil:
            rtc = dbresults(self.dbproc)
            self._rows_affected = dbcount(self.dbproc)
            if self._sent_by_rpc:
                # The server sends output parameters after all results, so do not
                # cancel them.
                while rtc == SUCCEED:
                    dbcanquery(self.dbproc)
                    rtc = dbresults(self.dbproc)
        self.save_identity()

        rtc = db_cancel(self)
        check_and_raise(rtc, self)
        log("_mssql.MSSQLConnection.execute_non_query() END")

    cpdef execute_query(self, query_string, params=NoParams):
        """Send a query that returns results to the server.

        Pending results or rows of a previous command are discarded silently.
        After this call, iterate over the connection to get the rows returned by
        the query. After all rows have been read, :attr:`rows_affected` holds the
        number of rows returned by the last command (this is how SQL Server
        reports it).

        The query may contain placeholders for *params*. The values are quoted and
        put into the SQL text or, if :attr:`server_side_params` is true, sent
        separately from it. This method is intended for queries that return results,
        such as ``SELECT``.

        Args:
            query_string (str): The SQL to execute.
            params: A single value, a tuple or a dict of parameters.

        Raises:
            MSSQLDatabaseException: The server reported an error.
            MSSQLDriverException: The connection is closed.

        Example::

            conn.execute_query('SELECT * FROM empl WHERE id=%d', 13)
            conn.execute_query('SELECT * FROM empl WHERE id IN %s', ((5, 6),))
            conn.execute_query('SELECT * FROM empl WHERE name=%s', 'John Doe')
            conn.execute_query('SELECT * FROM empl WHERE name LIKE %s', 'J%')
            conn.execute_query(
                'SELECT * FROM empl WHERE name=%(name)s AND city=%(city)s',
                {'name': 'John Doe', 'city': 'Nowhere'})
            conn.execute_query('SELECT * FROM cust WHERE salesrep=%s AND id IN (%s)',
                               ('John Doe', (1, 2, 3)))
            conn.execute_query('SELECT * FROM empl WHERE id IN %s', (tuple(range(4)),))
            conn.execute_query('SELECT * FROM empl WHERE id IN %s', ((3, 5, 7, 11),))
        """
        log("_mssql.MSSQLConnection.execute_query() BEGIN")
        self.format_and_run_query(query_string, params)
        self.get_result()
        log("_mssql.MSSQLConnection.execute_query() END")

    cpdef execute_row(self, query_string, params=NoParams):
        """Send a query to the server and return the first row of the result.

        Pending results or rows of a previous command are discarded silently.
        The query may contain placeholders for *params*, as in :meth:`execute_query`.

        This method is useful if you want just a single row and don't want to
        iterate over the connection. It works the same as ``next(iter(conn))``.
        Remaining rows, if any, can still be iterated after calling this method.

        Args:
            query_string (str): The SQL to execute.
            params: A single value, a tuple or a dict of parameters.

        Returns:
            dict: The row, keyed by both the 0-based column index and the column
            name, or ``None`` if the result has no rows.

        Raises:
            MSSQLDatabaseException: The server reported an error.
            MSSQLDriverException: The connection is closed.

        Example::

            empinfo = conn.execute_row('SELECT * FROM employees WHERE empid=%d', 10)
        """
        log("_mssql.MSSQLConnection.execute_row()")
        self.format_and_run_query(query_string, params)
        return self.fetch_next_row(0, ROW_FORMAT_DICT)

    cpdef execute_scalar(self, query_string, params=NoParams):
        """Send a query to the server and return the first column of the first row.

        Pending results or rows of a previous command are discarded silently.
        The query may contain placeholders for *params*, as in :meth:`execute_query`.

        This method is useful if you want just a single value. It works the same
        as ``next(iter(conn))[0]``. Remaining rows, if any, can still be iterated
        after calling this method.

        Args:
            query_string (str): The SQL to execute.
            params: A single value, a tuple or a dict of parameters.

        Returns:
            The value, or ``None`` if the result has no rows.

        Raises:
            MSSQLDatabaseException: The server reported an error.
            MSSQLDriverException: The connection is closed.

        Example::

            count = conn.execute_scalar('SELECT COUNT(*) FROM employees')
        """
        cdef RETCODE rtc
        log("_mssql.MSSQLConnection.execute_scalar()")

        self.format_and_run_query(query_string, params)
        self.get_result()

        with nogil:
            rtc = dbnextrow(self.dbproc)

        self._rows_affected = dbcount(self.dbproc)

        if rtc == NO_MORE_ROWS:
            self.clear_metadata()
            self.last_dbresults = 0
            return None

        return self.get_row(rtc, ROW_FORMAT_TUPLE)[0]

    cdef next_row(self, int row_format):
        """Return the next row like next(self.get_iterator(row_format))."""
        assert_connected(self)
        clr_err(self)
        return self.fetch_next_row(1, row_format)

    cdef fetch_next_row(self, int throw, int row_format):
        cdef RETCODE rtc
        log("_mssql.MSSQLConnection.fetch_next_row() BEGIN")
        try:
            if self.unread is not None:
                rows = self.fetch_rows(1, row_format)
                if rows:
                    return rows[0]
                if throw:
                    raise StopIteration
                return None

            self.get_result()

            if self.last_dbresults == NO_MORE_RESULTS:
                log("_mssql.MSSQLConnection.fetch_next_row(): NO MORE RESULTS")
                self.clear_metadata()
                if throw:
                    raise StopIteration
                return None

            with nogil:
                rtc = dbnextrow(self.dbproc)

            check_cancel_and_raise(rtc, self)

            if rtc == NO_MORE_ROWS:
                log("_mssql.MSSQLConnection.fetch_next_row(): NO MORE ROWS")
                self.clear_metadata()
                # 'rows_affected' is nonzero only after all records are read
                self._rows_affected = dbcount(self.dbproc)
                if throw:
                    raise StopIteration
                return None

            return self.get_row(rtc, row_format)
        finally:
            log("_mssql.MSSQLConnection.fetch_next_row() END")

    cdef list fetch_rows(self, Py_ssize_t limit, int row_format):
        """
        Return the next rows of the current result, at most limit, or all if it is
        negative. Fewer rows than limit mean that the result has ended. It never reads
        more than limit rows. If a value cannot be converted, the rows that were read
        after it are kept in self.unread for the next call.

        The rows are read in blocks. The GIL is released once per block, not once per
        row: threads that take turns at every row spend most of the time waiting.
        """
        cdef list rows = []
        cdef _RowBlock block
        cdef RETCODE rtc
        cdef Py_ssize_t wanted
        log("_mssql.MSSQLConnection.fetch_rows()")

        assert_connected(self)
        clr_err(self)
        self.get_result()
        if self.last_dbresults == NO_MORE_RESULTS:
            self.clear_metadata()
            return rows

        block = self.unread
        while limit < 0 or len(rows) < limit:
            if block is not None:
                if block.next_row < block.num_rows:
                    self.unread = block
                    try:
                        block.convert(self, row_format, rows, limit)
                    except:
                        self.save_error()
                        raise
                    continue

                # What followed the rows of the block, e.g. an error, comes after them.
                self.restore_error()
                self.unread = None
                rtc = block.rtc
                block.rtc = REG_ROW
                if rtc != REG_ROW or self.last_msg_severity:
                    check_cancel_and_raise(rtc, self)
                if rtc == NO_MORE_ROWS:
                    self.clear_metadata()
                    # 'rows_affected' is nonzero only after all records are read
                    self._rows_affected = dbcount(self.dbproc)
                    return rows
                if rtc != REG_ROW:
                    # A row of a COMPUTE clause: it has columns of its own.
                    rows.append(self.get_row(rtc, row_format))
                    continue

            wanted = BLOCK_ROWS if limit < 0 else min(limit - len(rows), BLOCK_ROWS)
            if block is None or block.max_rows < wanted:
                block = _RowBlock(wanted, self.num_columns)
            assert_connected(self)
            clr_err(self)
            with nogil:
                block.read(self, wanted)
        if block is not None and block.next_row == block.num_rows and block.rtc == REG_ROW:
            self.restore_error()
            self.unread = None
            if self.last_msg_severity:
                # It arrived together with the last row.
                check_cancel_and_raise(REG_ROW, self)
        return rows

    cdef input_to_client(self, value):
        """
        Convert bytes passed by the application to the character set used to
        exchange data with FreeTDS. Other types are returned unchanged.
        """
        if self._input_charset is not None and isinstance(value, (bytes, bytearray)):
            return value.decode(self._input_charset).encode(self.charset)
        return value

    cdef format_and_run_query(self, query_string, params=NoParams, bint encoded=False):
        """
        This is a helper function, which does most of the work needed by any
        execute_*() function. It returns NULL on error, None on success.
        If encoded is true query_string is already in the client character set.

        With server_side_params a query with a placeholder is sent by
        run_with_params(). That depends on the query only, never on the values, as it
        decides e.g. how long a temporary table lives.
        """
        cdef RETCODE rtc

        # For Python 3, we need to convert unicode to byte strings
        cdef bytes query_string_bytes
        cdef char *query_string_cstr

        log("_mssql.MSSQLConnection.format_and_run_query() BEGIN")

        try:
            # Cancel any pending results
            self.cancel()

            if not encoded:
                query_string = self.input_to_client(query_string)

            self._sent_by_rpc = False
            if params is not NoParams:
                if self._server_side_params:
                    query_string, declarations, values, used = _bind_params(
                        query_string, params, self.use_datetime2, self.charset, 1)
                    if used > 0:
                        self.run_with_params(query_string, declarations, values)
                        return
                    log("_mssql.MSSQLConnection.format_and_run_query() no placeholder, sending a batch")
                else:
                    query_string = self.format_sql_command(query_string, params)

            # For Python 3, we need to convert unicode to byte strings
            query_string_bytes = ensure_bytes(query_string, self.charset)
            query_string_cstr = query_string_bytes

            if self._identity_by_rpc and _may_insert(query_string_bytes, self.charset):
                self._identity_by_rpc = False

            log(query_string_cstr)
            if self.debug_queries:
                sys.stderr.write("#%s#\n" % query_string)

            # Prepare the query buffer
            self.request_count += 1
            dbcmd(self.dbproc, query_string_cstr)

            # Execute the query
            rtc = db_sqlexec(self.dbproc)

            check_cancel_and_raise(rtc, self)
        finally:
            log("_mssql.MSSQLConnection.format_and_run_query() END")

    cdef run_with_params(self, bytes statement, list declarations, list values):
        """
        Send a statement and its parameters through sp_executesql. The arguments are
        those returned by _bind_params().

        The caller must have called cancel(): the server rejects a call while results
        are pending.
        """
        cdef RETCODE rtc
        cdef bytes data
        cdef int wire_type
        cdef Py_ssize_t length
        cdef int limit = MAX_QUERY_PARAMS
        log("_mssql.MSSQLConnection.run_with_params() BEGIN")

        # SCOPE_IDENTITY() is NULL or outdated after the call, so get the id in an
        # output parameter. Text added after an open literal or comment would become
        # part of it; the server rejects such a query anyway.
        cdef bint capture = (_may_insert(statement, self.charset)
                             and not _ends_in_open_text(statement, self.charset))
        if capture:
            limit -= 1
            statement += _CAPTURE_IDENTITY
            declarations = declarations + [_IDENTITY_DECLARATION]

        if len(values) > limit:
            raise MSSQLDriverException(
                f"The query has {len(values)} parameters, but SQL Server accepts "
                f"at most {limit}")

        # DB-Library stores pointers to the data, so this list must live until
        # dbrpcsend() returns.
        cdef list arguments = [_statement_argument(statement)]
        if declarations:
            arguments.append(_statement_argument(
                _DECLARATION_SEPARATOR.join(declarations)))
            arguments += values

        if PYMSSQL_DEBUG == 1:
            print(f"_mssql.MSSQLConnection.run_with_params(): {len(statement)} bytes, "
                  f"{len(values)} parameters", file=sys.stderr)
        if self.debug_queries:
            sys.stderr.write("#%s#\n" % _describe_call(
                statement, declarations, values, self.charset))

        # A procedure prepared before must not send this call.
        self.prepared_call = NULL
        try:
            dbrpcinit(self.dbproc, "", DBRPCRESET)
            rtc = dbrpcinit(self.dbproc, "sp_executesql", 0)
            check_cancel_and_raise(rtc, self)

            for wire_type, data in arguments:
                length = len(data)
                if length > MAX_INT:
                    raise MSSQLDriverException("A query parameter is larger than 2 GB")
                if wire_type in (SYBINT4, SYBFLT8):
                    length = -1
                rtc = dbrpcparam(self.dbproc, "", 0, wire_type, -1, <DBINT>length,
                                 <BYTE *><char *>data)
                check_cancel_and_raise(rtc, self)
            if capture:
                # As text, because FreeTDS sends the scale of a NULL decimal as 0.
                rtc = dbrpcparam(self.dbproc, "", DBRPCRETURN, SYBVARCHAR, -1, 0, NULL)
                check_cancel_and_raise(rtc, self)

            self.request_count += 1
            if capture:
                self._identity = None
                self._identity_by_rpc = True
                self._identity_pending = True
                self._identity_request = self.request_count
            self._sent_by_rpc = True
            with nogil:
                rtc = dbrpcsend(self.dbproc)
            check_cancel_and_raise(rtc, self)

            rtc = db_sqlok(self.dbproc)
            check_cancel_and_raise(rtc, self)
        finally:
            # DB-Library keeps a call that was not sent, and its pointers. On a dead
            # connection, e.g. after a timeout, this would only add another error.
            if self.dbproc != NULL and self._connected:
                dbrpcinit(self.dbproc, "", DBRPCRESET)
            log("_mssql.MSSQLConnection.run_with_params() END")

    cdef format_sql_command(self, format, params=NoParams):
        log("_mssql.MSSQLConnection.format_sql_command()")
        return _substitute_params(format, params, self.use_datetime2, self.charset, self)

    def executemany(self, query_string, seq_of_parameters, batch_size):
        """Execute a query once for each set of parameters, in batches.

        The formatted queries are joined with a newline and ``;``, and sent
        *batch_size* at a time. A batch is sent earlier if adding the next query
        would make it reach :attr:`max_query_size`. The results of each batch are
        read and discarded, except those of the last batch.

        If :attr:`server_side_params` is true, the values are not put into the
        queries. Each batch is then one call of ``sp_executesql`` and has at most
        2097 parameters.

        Args:
            query_string (str): The SQL to execute; see :meth:`execute_query` for
                the placeholders.
            seq_of_parameters (Sequence): The parameters for each execution; it
                must support :func:`len`.
            batch_size (int): The maximum number of queries sent at a time.

        Raises:
            MSSQLDatabaseException: The server reported an error.
            MSSQLDriverException: The connection is closed.
        """
        cdef RETCODE rtc
        cdef bytes query_string_bytes
        cdef char *query_string_cstr
        log("_mssql.MSSQLConnection.executemany()")

        query_string = self.input_to_client(query_string)
        if batch_size > 1 and _ends_in_open_text(query_string, self.charset):
            # The next query would end the open text, and its values would be
            # executed. Sent alone, the query is rejected by the server.
            log("_mssql.MSSQLConnection.executemany() unterminated query, not batched")
            batch_size = 1

        if self._server_side_params:
            self._executemany_params(query_string, seq_of_parameters, batch_size)
            return

        sqls_size, sqls = 0, []
        for n, params in enumerate(seq_of_parameters, start=1):
            sql = self.format_sql_command(query_string, params)
            sqls_size += len(sql) + len(_BATCH_SEPARATOR)
            if len(sqls) < batch_size and sqls_size < self.max_query_size:
                sqls.append(sql)
                if n < len(seq_of_parameters) and len(sqls) < batch_size:
                    continue
                if PYMSSQL_DEBUG == 1:
                    print(f"\n_mssql.MSSQLConnection.executemany(1) {n=} {batch_size=} {sqls_size=} {len(sqls)=}")
                query_string_bytes = _BATCH_SEPARATOR.join(sqls)
                sqls_size, sqls = 0, []
            else:
                if PYMSSQL_DEBUG == 1:
                    sqls_size -= len(sql) + len(_BATCH_SEPARATOR)
                    print(f"\n_mssql.MSSQLConnection.executemany(2) {n=} {batch_size=} {sqls_size=} {len(sqls)=}")
                query_string_bytes = _BATCH_SEPARATOR.join(sqls)
                sqls_size, sqls = len(sql) + len(_BATCH_SEPARATOR), [ sql ]

            self.format_and_run_query(query_string_bytes, NoParams, True)
            self.get_result()

        if sqls:
            if PYMSSQL_DEBUG == 1:
                print(f"\n_mssql.MSSQLConnection.executemany(3) {n=} {batch_size=} {sqls_size=} {len(sqls)=}")
            query_string_bytes = _BATCH_SEPARATOR.join(sqls)
            self.format_and_run_query(query_string_bytes, NoParams, True)
            self.get_result()

    cdef _executemany_params(self, query_string, seq_of_parameters, batch_size):
        """
        Run executemany() with server-side parameters. DB-Library sends one call per
        request, so the statements of a batch are joined into one call, in which the
        parameters are numbered consecutively.
        """
        cdef list statements = []
        cdef list declarations = []
        cdef list values = []
        # What run_with_params() may add; part of the size of every batch.
        cdef Py_ssize_t overhead = len(_CAPTURE_IDENTITY) + len(_IDENTITY_DECLARATION)
        # The size of the statements, declarations and values.
        cdef Py_ssize_t size = overhead
        cdef Py_ssize_t replaced = 0    # placeholders in the batch

        def bind(params):
            statement, row_declarations, row_values, used = _bind_params(
                query_string, params, self.use_datetime2, self.charset, len(values) + 1)
            row_size = (len(statement) + len(_BATCH_SEPARATOR)
                        + sum([len(declaration) + len(_DECLARATION_SEPARATOR)
                               for declaration in row_declarations])
                        + sum([len(data) for _, data in row_values]))
            return statement, row_declarations, row_values, used, row_size

        def send():
            nonlocal statements, declarations, values, size, replaced
            statement = _BATCH_SEPARATOR.join(statements)
            if PYMSSQL_DEBUG == 1:
                print(f"_mssql.MSSQLConnection._executemany_params(): {len(statements)} rows, "
                      f"{len(values)} parameters, {len(statement)} bytes of SQL",
                      file=sys.stderr)
            if replaced > 0:
                # Also resets last_dbresults, without which get_result() would not
                # read the results of this batch.
                self.cancel()
                self.run_with_params(statement, declarations, values)
            else:
                self.format_and_run_query(statement, NoParams, True)
            self.get_result()
            statements, declarations, values, size, replaced = [], [], [], overhead, 0

        for params in seq_of_parameters:
            if statements and len(statements) >= batch_size:
                send()
            row = bind(params)
            # One parameter less than the limit, for the id of an INSERT. A single row
            # above a limit is sent alone: run_with_params() or the server rejects it.
            if statements and (len(values) + len(row[2]) > MAX_QUERY_PARAMS - 1
                               or size + row[4] >= self._max_query_size):
                send()
                row = bind(params)  # numbered from 1
            statements.append(row[0])
            declarations += row[1]
            values += row[2]
            replaced += row[3]
            size += row[4]

        if statements:
            send()

    def execute_many(self, query_string, seq_of_parameters, batch_size):
        """Alias of :meth:`executemany`, named like the other ``execute_*`` methods.

        .. versionadded:: 2.4.9
        """
        return self.executemany(query_string, seq_of_parameters, batch_size)

    def get_header(self):
        """Return the DB-API compliant description of the current result.

        This method is infrastructure and doesn't need to be called by your code.
        Only the name and the DB-API type code are filled; the rest is ``None``,
        as the specification permits.

        Returns:
            tuple: One 7-item tuple per column, or ``None`` if the current result
            has no columns.
        """
        cdef int col
        log("_mssql.MSSQLConnection.get_header() BEGIN")
        try:
            self.get_result()

            if self.num_columns == 0:
                log("_mssql.MSSQLConnection.get_header(): num_columns == 0")
                return None

            header_tuple = []
            for col in xrange(1, self.num_columns + 1):
                col_name = self.column_names[col - 1]
                col_type = self.column_types[col - 1]
                header_tuple.append((col_name, col_type, None, None, None, None, None))
            return tuple(header_tuple)
        finally:
            log("_mssql.MSSQLConnection.get_header() END")

    def get_iterator(self, int row_format):
        """Return an iterator over the rows of the current result.

        ``iter(conn)`` always returns rows as dicts; this method lets you choose.

        Args:
            row_format (int): :data:`ROW_FORMAT_TUPLE` for tuples or
                :data:`ROW_FORMAT_DICT` for dicts keyed by both the 0-based column
                index and the column name.

        Raises:
            MSSQLDriverException: The connection is closed.
        """
        assert_connected(self)
        clr_err(self)
        return MSSQLRowIterator(self, row_format)

    cdef receive_identity(self):
        """
        Get the id of an INSERT sent by run_with_params() before its results are
        cancelled. The server sends it after all results, so an application that has
        read all rows has not received it yet. Unread rows are not skipped, as there
        can be many: the id is then lost.
        """
        cdef RETCODE rtc
        if not self._identity_pending or self._identity_request != self.request_count:
            return
        if self.unread is not None and (
                self.unread.next_row < self.unread.num_rows or self.unread.rtc == FAIL):
            # Rows are left, or an error ended the results.
            return
        clr_err(self)
        with nogil:
            rtc = dbnextrow(self.dbproc)
            while rtc == NO_MORE_ROWS:
                rtc = dbresults(self.dbproc)
                if rtc == SUCCEED:
                    rtc = dbnextrow(self.dbproc) if dbnumcols(self.dbproc) > 0 else NO_MORE_ROWS
        if not self._connected:
            # E.g. after a timeout.
            raise_MSSQLDatabaseException(self)
        # Like cancel(), ignore errors in results that the application did not read.
        clr_err(self)
        if rtc == NO_MORE_RESULTS:
            self.save_identity()

    cdef save_identity(self):
        """
        Store the id that a call of run_with_params() returned. The results of that
        call have ended, or another request has replaced them.
        """
        cdef BYTE *data
        if not self._identity_pending:
            return
        self._identity_pending = False
        if self._identity_request == self.request_count and dbnumrets(self.dbproc) > 0:
            data = dbretdata(self.dbproc, 1)
            if data != NULL:
                self._identity = _text_to_decimal(
                    (<char *>data)[:dbretlen(self.dbproc, 1)].decode('ascii', 'replace'))
        if PYMSSQL_DEBUG == 1:
            print(f"_mssql.MSSQLConnection.save_identity(): captured="
                  f"{self._identity is not None}", file=sys.stderr)

    cdef get_result(self):
        cdef int coltype

        log("_mssql.MSSQLConnection.get_result() BEGIN")

        try:
            if self.last_dbresults:
                log("_mssql.MSSQLConnection.get_result(): last_dbresults == True, return None")
                return None

            self.clear_metadata()

            # Since python doesn't have a do/while loop do it this way
            while True:
                with nogil:
                    self.last_dbresults = dbresults(self.dbproc)
                self.num_columns = dbnumcols(self.dbproc)
                if self.last_dbresults != SUCCEED or self.num_columns > 0:
                    break
            check_cancel_and_raise(self.last_dbresults, self)

            self._rows_affected = dbcount(self.dbproc)

            if self.last_dbresults == NO_MORE_RESULTS:
                self.num_columns = 0
                self.save_identity()
                log("_mssql.MSSQLConnection.get_result(): NO_MORE_RESULTS, return None")
                return None

            self.num_columns = dbnumcols(self.dbproc)

            if PYMSSQL_DEBUG == 1:
                print(f"_mssql.MSSQLConnection.get_result(): {self.num_columns=}", file=sys.stderr)

            column_names = list()
            column_types = list()

            for col in xrange(1, self.num_columns + 1):
                col_name = dbcolname(self.dbproc, col)
                if not col_name:
                    self.num_columns -= 1
                    return None

                column_name = col_name.decode(self._charset)
                column_names.append(column_name)
                coltype = dbcoltype(self.dbproc, col)
                column_types.append(get_api_coltype(coltype))

            self.column_names = tuple(column_names)
            self.column_types = tuple(column_types)
        finally:
            log("_mssql.MSSQLConnection.get_result() END")

    cdef get_row(self, int row_info, int row_format):
        cdef DBPROCESS *dbproc = self.dbproc
        cdef int col
        cdef int col_type
        cdef int len
        cdef BYTE *data
        cdef tuple trecord
        cdef dict drecord
        log("_mssql.MSSQLConnection.get_row()")

        if (PYMSSQL_DEBUG == 1):
            global _row_count
            _row_count += 1

        if row_format == _ROW_FORMAT_TUPLE:
            trecord = PyTuple_New(self.num_columns)
        elif row_format == _ROW_FORMAT_DICT:
            drecord = dict()

        for col in xrange(1, self.num_columns + 1):
            # These only read memory. Releasing the GIL would cost more than the calls.
            data = get_data(dbproc, row_info, col)
            col_type = get_type(dbproc, row_info, col)
            len = get_length(dbproc, row_info, col)

            if data == NULL:
                value = None
            else:
                if (PYMSSQL_DEBUG == 1):
                    global _row_count
                    print('Processing row %d, column %d,' \
                        'Got data=%x, coltype=%d, len=%d\n', _row_count, col,
                        data, col_type, len, file=sys.stderr)
                value = self.convert_db_value(data, col_type, len)

            if row_format == _ROW_FORMAT_TUPLE:
                Py_INCREF(value)
                PyTuple_SetItem(trecord, col - 1, value)
            elif row_format == _ROW_FORMAT_DICT:
                name = self.column_names[col - 1]
                drecord[col - 1] = value
                if name:
                    drecord[name] = value

        if row_format == _ROW_FORMAT_TUPLE:
            return trecord
        elif row_format == _ROW_FORMAT_DICT:
            return drecord

    def init_procedure(self, procname):
        """Prepare a call of a stored procedure.

        This discards a call that was prepared on the connection but not executed.

        Args:
            procname (str): The name of the stored procedure.

        Returns:
            MSSQLStoredProcedure: An object to bind parameters to and execute the
            procedure with.

        Raises:
            MSSQLDriverException: The connection is closed, the name contains a NUL
                character, or the TDS version of the connection is below 7.0, which
                has no remote procedure calls, or cannot be detected.
        """
        log("_mssql.MSSQLConnection.init_procedure()")
        return MSSQLStoredProcedure(procname.encode(self.charset), self)

    def nextresult(self):
        """Move to the next result, skipping all pending rows.

        Any rows remaining in the current result are fetched and discarded.

        Returns:
            ``1`` if another result is available, ``None`` otherwise.

        Raises:
            MSSQLDatabaseException: The server reported an error.
            MSSQLDriverException: The connection is closed.
        """

        cdef RETCODE rtc
        log("_mssql.MSSQLConnection.nextresult()")

        assert_connected(self)
        clr_err(self)

        if self.unread is not None:
            # Skip its rows, but not an error after them.
            rtc = self.unread.rtc
            self.restore_error()
            self.unread = None
            check_cancel_and_raise(rtc, self)
            clr_err(self)

        rtc = dbnextrow(self.dbproc)
        check_cancel_and_raise(rtc, self)

        while rtc != NO_MORE_ROWS:
            rtc = dbnextrow(self.dbproc)
            check_cancel_and_raise(rtc, self)

        self.last_dbresults = 0
        self.get_result()

        if self.last_dbresults != NO_MORE_RESULTS:
            return 1

    def select_db(self, dbname):
        """Make the given database the current one.

        Args:
            dbname (str): The name of the database.

        Note:
            The result of DB-Library's ``dbuse()`` is not checked, so no exception
            is raised here if the database cannot be used. Check the current
            database with :meth:`cur_db_name`.
        """
        cdef RETCODE rtc
        log("_mssql.MSSQLConnection.select_db()")

        # For Python 3, we need to convert unicode to byte strings
        cdef bytes dbname_bytes = dbname.encode('utf-8')
        cdef char *dbname_cstr = dbname_bytes

        with nogil:
            dbuse(self.dbproc, dbname_cstr)

    cdef bcp_init(self, object table_name):
        cdef DBPROCESS *dbproc = self.dbproc
        cdef RETCODE rtc
        cdef bytes table_name_bytes
        cdef char *table_name_cstr

        log("_mssql.MSSQLBCPContext.bcp_init()")

        # A bulk copy sets SCOPE_IDENTITY().
        self._identity_by_rpc = False
        self.bcp_open = False
        self.bcp_bound = 0

        table_name_bytes = ensure_bytes(self.input_to_client(table_name), self.charset)
        table_name_cstr = table_name_bytes

        with nogil:
            rtc = bcp_init(dbproc, table_name_cstr, NULL, NULL, DB_IN)
        check_cancel_and_raise(rtc, self)

    cdef bcp_hint(self, BYTE * value, int valuelen):
        cdef DBPROCESS *dbproc = self.dbproc
        cdef RETCODE rtc

        log("_mssql.MSSQLBCPContext.bcp_hint()")

        with nogil:
            rtc = bcp_options(dbproc, BCPHINTS, value, valuelen)
        check_cancel_and_raise(rtc, self)

    cdef bcp_keep_identity(self):
        cdef DBPROCESS *dbproc = self.dbproc
        cdef RETCODE rtc

        log("_mssql.MSSQLBCPContext.bcp_keep_identity()")

        with nogil:
            rtc = bcp_control(dbproc, BCPKEEPIDENTITY, 1)
        check_cancel_and_raise(rtc, self)

    cdef bcp_bind(self, object value, int is_none, int column_db_type, int position, BYTE **data):
        cdef DBPROCESS *dbproc = self.dbproc
        cdef RETCODE rtc
        cdef int length = -1

        log("_mssql.MSSQLBCPContext.bcp_bind()")

        if data[0] == NULL:
            self.convert_python_value(value, data, &column_db_type, &length)
        if is_none:
            # It doesn't matter which vartype we choose here since we are passing NULL.
            rtc = bcp_bind(
                dbproc,          # dbproc
                NULL,            # varaddr
                0,               # prefixlen
                0,               # varlen
                NULL,            # terminator
                0,               # termlen
                SYBVARCHAR,      # vartype
                position         # table_column
            )
        else:
            rtc = bcp_bind(
                dbproc,          # dbproc
                data[0],         # varaddr
                0,               # prefixlen
                length,          # varlen
                NULL,            # terminator
                0,               # termlen
                column_db_type,  # vartype
                position         # table_column
            )
            # FreeTDS stores length 0 as NULL. With -1 _bcp_get_col_data() in
            # its bcp.c uses strlen() of the buffer, so an empty value stays
            # empty. bcp_bind() itself rejects -1 since FreeTDS 1.6.
            if rtc == SUCCEED and length == 0:
                rtc = bcp_collen(dbproc, -1, position)

        check_cancel_and_raise(rtc, self)

    cdef bcp_batch(self):
        cdef DBPROCESS *dbproc = self.dbproc
        cdef int rows_inserted = -1

        log("_mssql.MSSQLBCPContext.bcp_batch()")

        # The rows end here, also if the server rejects them.
        self.bcp_open = False
        with nogil:
            rows_inserted = bcp_batch(dbproc)
        if rows_inserted == -1:
            raise_MSSQLDatabaseException(self)
        # bcp_batch() has started the next batch.
        self.bcp_open = True

    cpdef bcp_sendrow(self, object element, object column_ids, dict column_types, dict column_scales):
        """Send one row of a bulk copy; used by ``pymssql.Connection.bulk_copy``.

        :meta private:
        """
        cdef DBPROCESS *dbproc = self.dbproc
        cdef RETCODE rtc
        cdef int length = len(element)
        cdef int idx = -1
        cdef BYTE **datas = NULL
        cdef BYTE *no_data = NULL
        cdef bint first
        cdef int db_type = -1
        cdef int is_none = -1
        cdef int column_id = -1
        cdef object bind_value
        cdef object target

        log("_mssql.MSSQLBCPContext.bcp_sendrow()")

        # The iterator may have closed the connection.
        if not self._connected:
            raise MSSQLDriverException("Not connected to any MS SQL server")

        try:
            datas = <BYTE**> PyMem_Calloc(length, sizeof(BYTE *))
            if datas == NULL:
                raise MemoryError()

            try:
                for idx, col_value in enumerate(element):
                    if column_ids is None:
                        column_id = idx + 1
                    else:
                        try:
                            column_id = column_ids[idx]
                        except IndexError:
                            raise ValueError("Too few column IDs provided")
                    if col_value is None:
                        bind_value = col_value
                        db_type = 0
                        is_none = 1
                    else:
                        bind_value = col_value
                        if _is_date_or_time(col_value):
                            target = column_types.get(column_id)
                            if self.before_tds_7_3 and target in TDS_7_3_TYPES:
                                _bcp_temporal(col_value, target, column_id, NULL)
                                # Encoded below, unless FreeTDS does it.
                                bind_value = _bcp_iso_text(col_value, column_scales[column_id])
                                db_type = SYBVARCHAR
                            else:
                                db_type = _bcp_temporal(col_value, target, column_id, &datas[idx])
                        else:
                            db_type = py2db_type(type(col_value), col_value)
                        if self.encode_utf16 and isinstance(bind_value, unicode):
                            target = column_types.get(column_id)
                            if target in UNICODE_TYPES or (self.before_tds_7_3 and target in TDS_7_3_TYPES):
                                log("_mssql.MSSQLBCPContext.bcp_sendrow() UTF-16LE for Unicode column %d", column_id)
                                bind_value = _utf_16_le_encode(bind_value)[0]
                        is_none = 0
                    self.bcp_bind(bind_value, is_none, db_type, column_id, &datas[idx])

                # FreeTDS keeps the addresses of the previous row, whose memory is
                # free now. Send NULL for the columns that this row has no value for.
                for idx in range(length, self.bcp_bound):
                    column_id = idx + 1 if column_ids is None else column_ids[idx]
                    self.bcp_bind(None, 1, 0, column_id, &no_data)
                self.bcp_bound = length

                # It can wait for the server, e.g. for a lock.
                first = not self.bcp_open
                self.bcp_open = True
                with nogil:
                    rtc = bcp_sendrow(dbproc)
                if rtc == FAIL and first and any(
                        [message[1] > 10 for message in self.messages]):
                    # The server has refused the copy, so it waits for no rows.
                    self.bcp_open = False
                check_cancel_and_raise(rtc, self)
            finally:
                for idx in range(0, length):
                    PyMem_Free(datas[idx])
        finally:
            PyMem_Free(datas)

    cdef bcp_done(self):
        cdef DBPROCESS *dbproc = self.dbproc
        cdef int rows_inserted = -1

        log("_mssql.MSSQLBCPContext.bcp_done()")

        # The rows end here, also if the server rejects them.
        self.bcp_open = False
        with nogil:
            rows_inserted = bcp_done(dbproc)

        if rows_inserted == -1:
            raise_MSSQLDatabaseException(self)


##################################
## MSSQL Stored Procedure Class ##
##################################
cdef class MSSQLStoredProcedure:
    """A call of a stored procedure.

    Create it with :meth:`MSSQLConnection.init_procedure`, then :meth:`bind` the
    parameters and :meth:`execute` it. It needs TDS 7.0 or later.
    """

    property connection:
        """MSSQLConnection: The underlying connection."""
        def __get__(self):
            return self.conn

    property name:
        """bytes: The name of the procedure that this object represents."""
        def __get__(self):
            return self.procname

    property parameters:
        """dict: The parameters that have been bound to this procedure.

        Each value is stored under its 0-based position and, if it has one, under
        its name. After :meth:`execute` the values of output parameters are
        replaced with the values the procedure returned; if it returned rows, see
        :meth:`read_outputs`.
        """
        def __get__(self):
            return self.params

    def __init__(self, bytes name, MSSQLConnection connection):
        cdef RETCODE rtc
        log("_mssql.MSSQLStoredProcedure.__init__()")

        assert_connected(connection)
        if b'\0' in name:
            raise MSSQLDriverException('The name of a procedure cannot contain a NUL character')
        # We firstly want to check if tdsver is >= 7 as anything less
        # doesn't support remote procedure calls.
        cdef int version = dbtds(connection.dbproc)
        if connection.tds_version is None or connection.tds_version < 7:
            raise MSSQLDriverException("Stored Procedures aren't "
                "supported with a TDS version less than 7. Got %r (%r)" % (connection.tds_version, version))

        self.conn = connection
        self.dbproc = connection.dbproc
        self.procname = name
        self.params = dict()
        self.output_indexes = list()
        self.lob_output_indexes = list()
        self.decimal_outputs = set()
        self._return_status = None
        self.param_count = 0
        self.had_positional = False
        self.skipped_positional = False

        with nogil:
            # FreeTDS keeps a call that was prepared but not executed, for example
            # because bind() failed, and would send it together with this one.
            dbrpcinit(self.dbproc, "", DBRPCRESET)
            rtc = dbrpcinit(self.dbproc, self.procname, 0)

        check_cancel_and_raise(rtc, self.conn)
        connection.prepared_call = <void *>self

    def __dealloc__(self):
        cdef _mssql_parameter_node *n
        cdef _mssql_parameter_node *p
        log("_mssql.MSSQLStoredProcedure.__dealloc__()")

        n = self.params_list
        p = NULL

        while n != NULL:
            PyMem_Free(n.value)
            p = n
            n = n.next
            PyMem_Free(p)

    def bind(self, object value, int dbtype, str param_name=None,
            int output=False, int null=False, int max_length=-1):
        """Bind a parameter to the stored procedure.

        *value* and *dbtype* are mandatory, the rest is optional. Named
        parameters cannot follow positional ones. An input parameter of an
        ``SQLINTN`` or ``SQLBITN`` type whose value is ``None`` is not bound, so
        the procedure's default applies, unless *null* is true. No positional
        parameter can follow a positional one that was left out like this.

        Args:
            value: The value of the parameter.
            dbtype (int): One of the ``SQL*`` constants of this module:
                ``SQLBINARY``, ``SQLBIT``, ``SQLBITN``, ``SQLCHAR``,
                ``SQLDATETIME``, ``SQLDATETIM4``, ``SQLDATETIMN``, ``SQLDECIMAL``,
                ``SQLFLT4``, ``SQLFLT8``, ``SQLFLTN``, ``SQLIMAGE``, ``SQLINT1``,
                ``SQLINT2``, ``SQLINT4``, ``SQLINT8``, ``SQLINTN``, ``SQLMONEY``,
                ``SQLMONEY4``, ``SQLMONEYN``, ``SQLNUMERIC``, ``SQLREAL``,
                ``SQLTEXT``, ``SQLVARBINARY``, ``SQLVARCHAR``, ``SQLUUID``,
                ``SQLDATE``, ``SQLTIME``, ``SQLDATETIME2`` or
                ``SQLDATETIMEOFFSET``. From TDS 7.3 on, a :class:`datetime.datetime`
                is sent as DATETIME2, or as DATETIMEOFFSET if it has a time zone,
                whichever of the date and time types is given; older versions send
                it as text. A :class:`datetime.time` is sent as TIME, or as text before
                TDS 7.3. Input values too long for the type are sent
                as NTEXT, TEXT or IMAGE, which SQL Server converts to the type of
                the parameter, except ``sql_variant``.
            param_name (str): The name of the parameter, in ``"@name"`` form.
                When ``None``, the parameter is positional.
            output (bool): The direction of the parameter. ``True`` means an
                output parameter, i.e. one that returns a value after the
                procedure has run (declared with the ``output`` suffix in SQL,
                e.g. ``@aname varchar(10) output``). *value* is sent to the server
                as the input value of the parameter; pass ``None`` to send NULL.
                A ``uniqueidentifier`` output parameter is the exception: its
                value is sent only if FreeTDS supports ``DBSETLCHARCONV``; older
                versions can't send it and NULL is sent instead.
                The number of decimals of a ``SQLDECIMAL`` or ``SQLNUMERIC`` value
                is that of the result. The result of a NULL one is received as
                text, which is exact for ``decimal`` parameters of the procedure.
            null (bool): Send NULL as the value of this parameter.
            max_length (int): The maximum length of the data returned in this
                parameter by the stored procedure; longer data is cut. The default is
                4000 characters or 8000 bytes, but 255 bytes for ``SQLBINARY``, which is
                padded to it. It is raised to the length of *value*. If *value* is longer
                than 4000 characters or 8000 bytes, results of any length are returned.

        Raises:
            MSSQLDriverException: A named parameter follows a positional one, a
                positional one follows one that was left out, the connection is
                closed, the procedure has already been executed, or the value cannot
                be converted or is out of range for *dbtype*.
            TypeError: The value has the wrong Python type for *dbtype*, or it is a
                :class:`datetime.time` with a time zone.
            ValueError: SQL Server does not support the UTC offset of a datetime.
            MSSQLDatabaseException: DB-Library rejected the parameter.
        """
        cdef int length = -1
        cdef bint decimal_as_text = False
        cdef bint is_text, non_ascii
        cdef RETCODE rtc
        cdef BYTE status
        cdef BYTE *data
        cdef bytes param_name_bytes
        cdef char *param_name_cstr
        cdef _mssql_parameter_node *pn
        log("_mssql.MSSQLStoredProcedure.bind()")

        assert_prepared(self)

        # Set status according to output being True or False
        status = DBRPCRETURN if output else <BYTE>0

        # Convert the PyObject to the db type
        self.conn.convert_python_value(value, &data, &dbtype, &length)

        # We support nullable input parameters by just not binding them.
        # An output parameter is always sent, as NULL, so that the server
        # sees it and later positional parameters keep their place.
        if dbtype in (SYBINTN, SYBBITN) and data == NULL:
            if not output and not null:
                if not param_name:
                    self.skipped_positional = True
                return
            if dbtype == SYBINTN:
                dbtype = SYBINT4

        # FreeTDS takes the scale of a decimal from its value and sends 0 for NULL,
        # so the server would round the result to an integer. Get it as text.
        if output and dbtype in (SYBDECIMAL, SYBNUMERIC) and (null or data == NULL):
            dbtype = SYBVARCHAR
            max_length = -1
            decimal_as_text = True

        # A VARCHAR or VARBINARY parameter holds at most 8000 bytes; older FreeTDS
        # versions truncate longer values. Send such input values as TEXT or IMAGE,
        # which SQL Server converts to the type of the parameter.
        # FreeTDS sends a string of up to 4000 bytes as NVARCHAR and a longer one
        # as VARCHAR, which fails for characters that are not in the code page of
        # the server. Send a non-ASCII string as NVARCHAR if it fits in 4000 UTF-16
        # characters, else as NTEXT, which cannot be converted to sql_variant.
        # Before TDS 7.2 FreeTDS 1.6.3 truncates NTEXT, so don't use it there.
        if data != NULL and not output and not null:
            if dbtype in (SYBVARCHAR, SYBCHAR):
                if length > 4000 and isinstance(value, str) and not value.isascii():
                    if len(value.encode('utf-16-le')) <= 8000:
                        dbtype = TDS_NVARCHAR
                    elif self.conn.tds_version >= 7.2:
                        dbtype = SYBNTEXT
                elif length > 8000:
                    dbtype = SYBTEXT
            elif dbtype in (SYBVARBINARY, SYBBINARY) and length > 8000:
                dbtype = SYBIMAGE

        # Store the converted parameter in our parameter list so we can
        # free() it later.
        if data != NULL:
            pn = <_mssql_parameter_node *>PyMem_Malloc(sizeof(_mssql_parameter_node))
            if pn == NULL:
                raise MSSQLDriverException('Out of memory')
            pn.next = self.params_list
            pn.value = data
            self.params_list = pn

        # FreeTDS copies the whole input value of an output parameter to a buffer of
        # max_length bytes (twice that for NVARCHAR), without checking that it fits.
        # Its default max_length is 255.
        if output and dbtype in (SYBVARCHAR, SYBCHAR, SYBVARBINARY, SYBBINARY):
            is_text = dbtype in (SYBVARCHAR, SYBCHAR)
            if max_length == -1:
                # A BINARY value is padded to max_length, so keep the default for it.
                max_length = 4000 if is_text else 255 if dbtype == SYBBINARY else 8000
            if data != NULL and not null:
                max_length = max(max_length, length)
                non_ascii = is_text and isinstance(value, str) and not value.isascii()
                if non_ascii and 4000 < length <= 8000 and len(value.encode('utf-16-le')) <= 8000:
                    dbtype = TDS_NVARCHAR
                    max_length = 4000
                elif length > (4000 if is_text else 8000):
                    if self.conn.tds_version >= 7.2:
                        dbtype = SYBNTEXT if is_text else SYBIMAGE
                        max_length = -1
                    elif length > 8000 or not value.isascii():
                        # The server rejects NTEXT and IMAGE output parameters.
                        raise MSSQLDriverException(
                            'Value of an output parameter is too long before TDS 7.2')

        # We may need to set the data length depending on the type being
        # passed to the server here.
        if dbtype in (SYBVARCHAR, SYBCHAR, SYBTEXT, SYBBINARY,
            SYBVARBINARY, SYBIMAGE, SYBNTEXT, TDS_NVARCHAR):
            if null or data == NULL:
                length = 0
                if not output:
                    max_length = -1
        else:
            # Fixed length data type
            if null or (output and data == NULL):
                length = 0
            elif output and dbtype == SYBUNIQUE and not self.conn.send_uuid_output:
                # FreeTDS since 0.95 and without the fix rejects a
                # uniqueidentifier value in dbrpcparam(), keep sending NULL
                length = 0
            max_length = -1

        # Add some monkey fixing for nullable bit types
        if dbtype == SYBBITN:
            if output:
                max_length = 1
                length = 0 if (null or data == NULL) else 1
            else:
                length = 0 if null else 1

        if status != DBRPCRETURN:
            max_length = -1

        if param_name:
            param_name_bytes = param_name.encode(self.conn.charset)
            if b'\0' in param_name_bytes:
                raise MSSQLDriverException('The name of a parameter cannot contain a NUL character')
            param_name_cstr = param_name_bytes
            if self.had_positional:
                raise MSSQLDriverException('Cannot bind named parameter after positional')
        else:
            if self.skipped_positional:
                raise MSSQLDriverException(
                    'Cannot bind a positional parameter after one that was left out '
                    'because its value is None. Use null=True to send NULL')
            param_name_cstr = ''
            self.had_positional = True

        if (PYMSSQL_DEBUG == 1):
            sys.stderr.write(
                "\n--- rpc_bind(name = '%s', status = %d, "
                "max_length = %d, data_type = %d, data_length = %d\n"
                % (param_name, status, max_length, dbtype, length)
            )

        with nogil:
            rtc = dbrpcparam(self.dbproc, param_name_cstr, status, dbtype,
                max_length, length, data)
        check_cancel_and_raise(rtc, self.conn)

        # Store the value in the parameters dictionary for returning
        # later, by name if that has been supplied.
        if param_name:
            self.params[param_name] = value
        self.params[self.param_count] = value
        if output:
            if dbtype in (SYBTEXT, SYBNTEXT, SYBIMAGE):
                self.lob_output_indexes.append(self.param_count)
            else:
                self.output_indexes.append(self.param_count)
        if decimal_as_text:
            self.decimal_outputs.add(self.param_count)
        self.param_count += 1

    def execute(self):
        """Run the stored procedure.

        Afterwards the procedure's result sets can be read from the connection. If
        there are none, the values of output parameters are available in
        :attr:`parameters`; otherwise see :meth:`read_outputs`.

        Returns:
            int: The return status of the procedure, or ``None`` if the procedure
            returned rows, as the server sends the status after them.

        Raises:
            MSSQLDatabaseException: The server reported an error.
            MSSQLDriverException: The connection is closed, the procedure has already
                been executed, another procedure call has been prepared on the
                connection, or the value of a decimal output parameter is not a
                finite number; see :meth:`read_outputs`.
        """
        cdef RETCODE rtc
        log("_mssql.MSSQLStoredProcedure.execute()")

        assert_prepared(self)

        # Cancel any pending results as this throws a server error
        # otherwise.
        self.conn.receive_identity()
        db_cancel(self.conn)

        # Send the RPC request
        self.conn.request_count += 1
        self.request_id = self.conn.request_count
        with nogil:
            rtc = dbrpcsend(self.dbproc)
        # DB-Library has discarded the call.
        self.conn.prepared_call = NULL
        check_cancel_and_raise(rtc, self.conn)

        # Wait for results to come back and return the return code, optionally
        # calling wait_callback first...
        rtc = db_sqlok(self.dbproc)

        check_cancel_and_raise(rtc, self.conn)

        return self.read_outputs()

    def read_outputs(self):
        """Store the values of output parameters in :attr:`parameters`.

        The server sends them after all result sets. :meth:`execute` calls this
        method, which is enough for a procedure that returns no rows. For other
        procedures call it again when :meth:`MSSQLConnection.nextresult` has
        returned ``None``.

        Returns:
            int: The return status of the procedure, or ``None`` if the server has
            not sent it yet or the connection has been used for another query.

        Raises:
            MSSQLDriverException: The connection is closed, or the value of a decimal
                output parameter is not a finite number. In the latter case the
                value is ``None`` and the other values are stored.

        .. versionadded:: 2.4.9
        """
        cdef int output_count, i, type, length, index
        cdef char *param_name_bytes
        cdef BYTE *data
        log("_mssql.MSSQLStoredProcedure.read_outputs()")

        # close() frees the DBPROCESS.
        assert_connected(self.conn)
        if self.request_id == 0 or self.request_id != self.conn.request_count:
            # Not executed yet, or the results on the connection are not those of
            # this call.
            log("_mssql.MSSQLStoredProcedure.read_outputs(): no results of this call")
            return None

        # Need to call this regardless of whether or not there are output
        # parameters in order for the return status to be correct.
        output_count = dbnumrets(self.dbproc)
        error = None

        # If there are any output parameters then we are going to want to
        # set the values in the parameters dictionary.
        if output_count:
            # The server sends TEXT, NTEXT and IMAGE values after all others.
            indexes = self.output_indexes + self.lob_output_indexes
            for i in xrange(1, output_count + 1):
                value = None
                index = indexes[i-1]
                with nogil:
                    type = dbrettype(self.dbproc, i)
                    param_name_bytes = dbretname(self.dbproc, i)
                    length = dbretlen(self.dbproc, i)
                    data = dbretdata(self.dbproc, i)

                param_name = param_name_bytes.decode('utf-8') if strlen(param_name_bytes) else None

                if index in self.decimal_outputs:
                    # The length of an empty string is 0 too, but its data isn't NULL.
                    if data != NULL:
                        text = (<char *>data)[:length].decode('ascii', 'replace')
                        value = _text_to_decimal(text)
                        if value is None and error is None:
                            # Raise it later, to store the other values first.
                            error = MSSQLDriverException(
                                f'Output parameter {param_name or index + 1} '
                                f'is not a number: {text!r}')
                elif data != NULL:
                    value = self.conn.convert_db_value(data, type, length)

                if param_name:
                    self.params[param_name] = value
                self.params[index] = value

        # Get the return value from the procedure ready for return. Cursor reads it
        # from the attribute if an exception is raised.
        self._return_status = dbretstatus(self.dbproc) if dbhasretstat(self.dbproc) else None

        if error is not None:
            raise error

        return self._return_status


cdef _text_to_decimal(str text):
    """Return text from the server as a finite Decimal, or None if it is not one."""
    if '_' in text:  # Decimal() allows it between digits
        return None
    try:
        value = decimal.Decimal(text)
    except decimal.InvalidOperation:
        return None
    return value if value.is_finite() else None


cdef void *_value_buffer(value) except NULL:
    """Allocate memory for bytes or a bytearray and a NUL byte after it."""
    cdef void *buffer
    # DB-Library takes the length as an int.
    if len(value) > MAX_INT:
        raise MSSQLDriverException("A value is larger than 2 GB")
    buffer = PyMem_Malloc(len(value) + 1)
    if buffer == NULL:
        raise MemoryError()
    return buffer


cdef int assert_prepared(MSSQLStoredProcedure proc) except -1:
    # close() frees the DBPROCESS.
    assert_connected(proc.conn)
    # DB-Library adds parameters to the call prepared last, and sends that one.
    if proc.conn.prepared_call != <void *>proc:
        if proc.request_id != 0:
            raise MSSQLDriverException("The stored procedure call has already been executed")
        raise MSSQLDriverException("Another stored procedure call has been prepared")
    return 0


cdef int check_and_raise(RETCODE rtc, MSSQLConnection conn) except 1:
    if rtc == FAIL:
        return maybe_raise_MSSQLDatabaseException(conn)
    elif get_last_msg_str(conn):
        return maybe_raise_MSSQLDatabaseException(conn)

cdef int check_cancel_and_raise(RETCODE rtc, MSSQLConnection conn) except 1:
    if rtc == FAIL:
        db_cancel(conn)
        return raise_MSSQLDatabaseException(conn)
    elif get_last_msg_str(conn):
        return maybe_raise_MSSQLDatabaseException(conn)

cdef char *get_last_msg_str(MSSQLConnection conn):
    # The thread-local keeps the state object, and so its buffer, alive.
    cdef _NoConnErrorState state
    if conn is not None:
        return conn.last_msg_str
    state = _no_conn_state()
    return state.last_msg_str

cdef char *get_last_msg_srv(MSSQLConnection conn):
    # The thread-local keeps the state object, and so its buffer, alive.
    cdef _NoConnErrorState state
    if conn is not None:
        return conn.last_msg_srv
    state = _no_conn_state()
    return state.last_msg_srv

cdef char *get_last_msg_proc(MSSQLConnection conn):
    # The thread-local keeps the state object, and so its buffer, alive.
    cdef _NoConnErrorState state
    if conn is not None:
        return conn.last_msg_proc
    state = _no_conn_state()
    return state.last_msg_proc

cdef int get_last_msg_no(MSSQLConnection conn):
    return conn.last_msg_no if conn is not None else _no_conn_state().last_msg_no

cdef int get_last_msg_severity(MSSQLConnection conn):
    return conn.last_msg_severity if conn is not None else _no_conn_state().last_msg_severity

cdef int get_last_msg_state(MSSQLConnection conn):
    return conn.last_msg_state if conn is not None else _no_conn_state().last_msg_state

cdef int get_last_msg_line(MSSQLConnection conn):
    return conn.last_msg_line if conn is not None else _no_conn_state().last_msg_line

cdef int maybe_raise_MSSQLDatabaseException(MSSQLConnection conn) except 1:
    if get_last_msg_severity(conn) < min_error_severity:
        return 0

    return raise_MSSQLDatabaseException(conn)

cdef str decode_msg(MSSQLConnection conn, const char *msg):
    # FreeTDS hands over messages in the client character set.
    cdef bytes raw = msg
    charset = (conn.charset if conn is not None else None) or 'utf-8'
    try:
        return raw.decode(charset, 'replace')
    except LookupError:
        return raw.decode('utf-8', 'replace')

cdef int raise_MSSQLDatabaseException(MSSQLConnection conn) except 1:
    error_msg = decode_msg(conn, get_last_msg_str(conn))
    if len(error_msg) == 0:
        error_msg = "Unknown error"

    ex = MSSQLDatabaseException((get_last_msg_no(conn), error_msg))
    (<MSSQLDatabaseException>ex).text = error_msg
    (<MSSQLDatabaseException>ex).srvname = decode_msg(conn, get_last_msg_srv(conn))
    (<MSSQLDatabaseException>ex).procname = decode_msg(conn, get_last_msg_proc(conn))
    (<MSSQLDatabaseException>ex).number = get_last_msg_no(conn)
    (<MSSQLDatabaseException>ex).severity = get_last_msg_severity(conn)
    (<MSSQLDatabaseException>ex).state = get_last_msg_state(conn)
    (<MSSQLDatabaseException>ex).line = get_last_msg_line(conn)
    # Cancelling reads the rest of the response, with the messages in it.
    db_cancel(conn)
    messages = conn.messages if conn is not None else _no_conn_state().messages
    # Clear the state before calling Python code, where a pending KeyboardInterrupt
    # may be raised. This makes a new list and leaves messages alone.
    clr_err(conn)
    (<MSSQLDatabaseException>ex).messages = tuple([
        exceptions.ServerMessage(
            number, severity, state, decode_msg(conn, server),
            decode_msg(conn, procedure), line, decode_msg(conn, text))
        for number, severity, state, server, procedure, line, text in messages])
    if PYMSSQL_DEBUG == 1:
        print(f"raise_MSSQLDatabaseException(): {len(messages)} server message(s)",
              file=sys.stderr)
    raise ex

cdef void assert_connected(MSSQLConnection conn) except *:
    log("_mssql.assert_connected()")
    if not conn._connected:
        raise MSSQLDriverException("Not connected to any MS SQL server")
    if conn.bcp_active:
        raise MSSQLDriverException("The connection is in use by bulk_copy()")

cdef inline BYTE *get_data(DBPROCESS *dbproc, int row_info, int col) nogil:
    return dbdata(dbproc, col) if row_info == REG_ROW else \
        dbadata(dbproc, row_info, col)

cdef inline int get_type(DBPROCESS *dbproc, int row_info, int col) nogil:
    return dbcoltype(dbproc, col) if row_info == REG_ROW else \
        dbalttype(dbproc, row_info, col)

cdef inline int get_length(DBPROCESS *dbproc, int row_info, int col) nogil:
    return dbdatlen(dbproc, col) if row_info == REG_ROW else \
        dbadlen(dbproc, row_info, col)

######################
## Helper Functions ##
######################
cdef int get_api_coltype(int coltype):
    if coltype in (SYBBIT, SYBINT1, SYBINT2, SYBINT4, SYBINT8, SYBINTN,
            SYBREAL, SYBFLT8, SYBFLTN):
        return NUMBER
    elif coltype in (SYBMONEY, SYBMONEY4, SYBMONEYN, SYBNUMERIC,
            SYBDECIMAL):
        return DECIMAL
    elif coltype in (SYBDATETIME, SYBDATETIME4, SYBDATETIMN):
        return DATETIME
    elif coltype in (SYBVARCHAR, SYBCHAR, SYBTEXT):
        return STRING
    else:
        return BINARY

def _add_port(server, port):
    """Return *server* as ``host:port``, the form FreeTDS expects.

    A port in *server* itself, after a colon or a comma, wins.
    """
    if ',' in server:
        server, port = server.rsplit(',', 1)
    try:
        ipaddress.IPv6Address(server)
        server = f'[{server}]'
    except ValueError:
        pass
    if ':' not in server or server.endswith(']'):
        server = f'{server}:{port}'
    return server

cdef int _tds_ver_str_to_constant(verstr) except -1:
    """
        http://www.freetds.org/userguide/choosingtdsprotocol.html
    """
    if verstr == '4.2':
        return DBVERSION_42
    if verstr == '7.0':
        return DBVERSION_70
    if verstr in ('7.1', '8.0'):
        return DBVERSION_71
    if verstr == '7.2':
        return DBVERSION_72
    if verstr == '7.3':
        return DBVERSION_73
    if verstr == '7.4':
        return DBVERSION_74
    if verstr == '8.0':
        return DBVERSION_71
    raise MSSQLException('unrecognized tds version: %s' % verstr)

#######################
## Quoting Functions ##
#######################
# SQL Server's maximum DECIMAL precision; a longer literal fails with error 1007.
_MAX_DECIMAL_LITERAL_DIGITS = 38

cdef str _quote_decimal(value):
    """
    Render a Decimal as a SQL Server decimal literal.

    str() uses scientific notation for small and large exponents, for example
    Decimal('-0.000000000000000001') -> '-1E-18'. SQL Server types such a literal
    as float, which is approximate: in a multi-row VALUES list the float type is
    applied to the whole column and silently rounds exact neighbouring values.
    Use plain fixed-point notation whenever SQL Server can hold the literal.
    """
    s = str(value)
    if 'E' not in s or not value.is_finite():
        return s
    fixed = format(value, 'f')
    integer, _, fraction = fixed.lstrip('-').partition('.')
    if len(integer.lstrip('0')) + len(fraction) > _MAX_DECIMAL_LITERAL_DIGITS:
        # No decimal literal can represent it; keep the float spelling.
        return s
    return fixed

cdef str _format_utcoffset(value):
    """
    Return the UTC offset of a datetime as '+HH:MM' or '-HH:MM', the form
    SQL Server accepts in DATETIMEOFFSET literals.

    Returns '' for naive values and for a zero offset (SQL Server treats a
    literal without an offset as +00:00). Raises ValueError for offsets
    that are not a whole number of minutes, which SQL Server cannot store.
    """
    offset = value.utcoffset()
    if not offset:
        return ''
    seconds = int(offset.total_seconds())
    if seconds % 60 or offset.microseconds:
        raise ValueError(
            f'UTC offset {offset} of {value!r} is not a whole number of '
            'minutes, which SQL Server does not support')
    sign = '-' if seconds < 0 else '+'
    hours, minutes = divmod(abs(seconds) // 60, 60)
    return f'{sign}{hours:02d}:{minutes:02d}'

cdef str _temporal_text(value, use_datetime2):
    """Return a datetime, date or time as the text of its literal, without quotes."""
    cdef char buf[64]
    cdef int length = 0
    # strftime() is slow, and not needed for the usual types.
    if PyDateTime_CheckExact(value):
        if datetime_tzinfo(value) is None:
            length = snprintf(
                buf, sizeof(buf), "%04d-%02d-%02d %02d:%02d:%02d.%0*d",
                datetime_year(value), datetime_month(value), datetime_day(value),
                datetime_hour(value), datetime_minute(value), datetime_second(value),
                <int>(6 if use_datetime2 else 3),
                <int>(datetime_microsecond(value) if use_datetime2
                      else datetime_microsecond(value) // 1000))
    elif PyDate_CheckExact(value):
        length = snprintf(buf, sizeof(buf), "%04d-%02d-%02d",
                          date_year(value), date_month(value), date_day(value))
    elif PyTime_CheckExact(value):
        length = snprintf(buf, sizeof(buf), "%02d:%02d:%02d.%06d", time_hour(value),
                          time_minute(value), time_second(value), time_microsecond(value))
    if length > 0:
        return PyUnicode_DecodeASCII(buf, length, NULL)
    if isinstance(value, datetime.datetime):
        t = value.strftime(f'{value.year:04}-%m-%d %H:%M:%S.')
        tz = _format_utcoffset(value)
        if use_datetime2 or tz or isinstance(value, datetime2):
            t += value.strftime('%f')
        else:
            t += f'{(value.microsecond // 1000):03d}'
        return t + tz
    if isinstance(value, datetime.date):
        return value.strftime(f'{value.year:04}-%m-%d')
    return value.strftime('%H:%M:%S.%f')

cdef _quote_simple_value(value, use_datetime2=False, charset='utf8'):
    # Subclasses can override methods such as replace() and __str__(), so use those
    # of the base type. Otherwise the text of a value could end up outside the quotes.

    # The most common types and character set.
    if charset == 'UTF-8':
        if type(value) is unicode:
            return PyUnicode_AsUTF8String("N'" + (<str>value).replace("'", "''") + "'")
        if type(value) is int or type(value) is float:
            return PyUnicode_AsUTF8String(repr(value))
        if PyDateTime_CheckExact(value) or PyDate_CheckExact(value):
            return PyUnicode_AsUTF8String("'" + _temporal_text(value, use_datetime2) + "'")

    if value == None:
        return b'NULL'

    if isinstance(value, bool):
        return ('1' if value else '0').encode(charset)

    if isinstance(value, float):
        return float.__repr__(value).encode(charset)

    if isinstance(value, int):
        return int.__repr__(value).encode(charset)

    if isinstance(value, decimal.Decimal):
        return _quote_decimal(decimal.Decimal(value)).encode(charset)

    if isinstance(value, uuid.UUID):
        return (f"N'{value}'").encode(charset)

    if isinstance(value, str):
        return ("N'" + str.replace(value, "'", "''") + "'").encode(charset)

    if isinstance(value, bytearray):
        return b'0x' + binascii.hexlify(bytes(value))

    if isinstance(value, bytes):
        value = b''.join((value,))
        # see if it can be decoded as ascii if there are no null bytes
        if b'\0' not in value:
            try:
                value.decode('ascii')
                return b"'" + value.replace(b"'", b"''") + b"'"
            except UnicodeDecodeError:
                pass

        # Python 3: handle bytes
        # @todo - Marc - hack hack hack
        if isinstance(value, bytes):
            return b'0x' + binascii.hexlify(value)

        # will still be string type if there was a null byte in it or if the
        # decoding failed.  In this case, just send it as hex.
        if isinstance(value, str):
            return '0x' + value.encode('hex')

    if isinstance(value, (datetime.date, datetime.time)):
        return f"'{_temporal_text(value, use_datetime2)}'".encode(charset)

    raise ValueError(f"Unsupported parameter type: {type(value)}")

cdef _quote_data(data, use_datetime2=False, charset='utf8'):
    """
        This function is supposed to take a simple value, tuple or dictionary,
        passed in via the params argument in the execute_* methods.
        It then quotes and flattens the arguments and returns them.
    """
    if isinstance(data, dict):
        result = {}
        for k, v in data.items():
            if isinstance(v, (list, tuple)):
                result[k] = b'(' + b','.join([ _quote_simple_value(_v, use_datetime2, charset) for _v in v ]) + b')'
            else:
                result[k] = _quote_simple_value(v, use_datetime2, charset)
        return result

    if isinstance(data, (list, tuple)):
        result = []
        for v in data:
            if isinstance(v, (list, tuple)):
                _v = b'(' + b','.join([ _quote_simple_value(_v, use_datetime2, charset) for _v in v ]) + b')'
            else:
                _v = _quote_simple_value(v, use_datetime2, charset)
            result.append(_v)
        return tuple(result)

    return ( _quote_simple_value(data, use_datetime2, charset), )

# Text in which a placeholder is not replaced: string literals, quoted names and
# comments. An unterminated one extends to the end of the query. '' in a literal
# reads as two adjacent literals. There are no repeated groups over single
# characters, as they take much memory for long literals. Only the start of a
# block comment is matched, because T-SQL allows comments inside comments:
# _comment_end() finds the end.
_PROTECTED_SQL = (
    r"'[^']*(?:'|\Z)"
    r'|"[^"]*(?:"|\Z)'
    r'|\[[^\]]*(?:\]\][^\]]*)*(?:\]|\Z)'
    r'|--[^\r\n]*'
    r'|/\*'
)
# Group 1 is the placeholder, None for protected text; group 2 of the name
# patterns is the key. The str patterns are for client charsets such as CP932,
# where a part of a character can have the value of a quote or bracket.
_POS_PARAM = _PROTECTED_SQL + r'|(%[sd])'
_NAME_PARAM = _PROTECTED_SQL + r'|(%\(([^\)]+)\)[sd])'
_re_pos_param = re.compile(_POS_PARAM.encode('ascii'), re.DOTALL)
_re_name_param = re.compile(_NAME_PARAM.encode('ascii'), re.DOTALL)
_re_pos_param_str = re.compile(_POS_PARAM, re.DOTALL)
_re_name_param_str = re.compile(_NAME_PARAM, re.DOTALL)
# Group 1 is a keyword of a statement that can insert rows. INNER MERGE JOIN,
# OPTION (MERGE JOIN) and OPTION (MERGE UNION) are hints.
_re_insert = re.compile(
    _PROTECTED_SQL
    + r'|(?<![\w@#$])(INSERT|MERGE(?!\s+(?:JOIN|UNION)\b))(?![\w@#$])',
    re.DOTALL | re.IGNORECASE)
_re_pos_placeholder = re.compile(br'%[sd]')
_re_name_placeholder = re.compile(br'%\(([^\)]+)\)[sd]')
# Group 1 is the start of a comment, None for the end.
_re_comment_mark = re.compile(br'(/\*)|\*/')
_re_comment_mark_str = re.compile(r'(/\*)|\*/')

cdef bytes _query_bytes(piece, charset):
    """Return a piece of a query, which is bytes or text, as bytes."""
    if isinstance(piece, bytes):
        return piece
    return piece.encode(charset, 'surrogateescape')

cdef Py_ssize_t _comment_end(source, Py_ssize_t pos, comment_mark):
    """
    Return the position after the block comment whose text starts at pos, that is
    after its '/*'. An unterminated comment extends to the end of the query.
    """
    cdef Py_ssize_t depth = 1
    for mark in comment_mark.finditer(source, pos):
        depth += 1 if mark.group(1) is not None else -1
        if depth == 0:
            return mark.end()
    return len(source)

cdef bint _ends_in_open_text(query, charset):
    """
    Return True if a query ends inside a string literal, quoted name or block
    comment. A "--" comment does not count, as a newline ends it.
    """
    cdef Py_ssize_t pos = 0
    cdef Py_ssize_t end
    if isinstance(query, bytes):
        query = query.decode(charset, 'surrogateescape')
    elif not isinstance(query, str):
        return False
    # A placeholder added after the query is found only outside such text.
    end = len(query) + 1
    query += '\n%s'
    while True:
        match = _re_pos_param_str.search(query, pos)
        if match is None:
            return True
        if match.start() == end:
            return False
        pos = match.end()
        if match.group() == '/*':
            pos = _comment_end(query, pos, _re_comment_mark_str)

cdef bint _may_insert(bytes query, charset):
    """Return True if INSERT or MERGE occurs in a query outside protected text."""
    cdef Py_ssize_t pos = 0
    cdef str text = query.decode(charset, 'surrogateescape')
    while True:
        match = _re_insert.search(text, pos)
        if match is None:
            return False
        if match.group(1) is not None:
            return True
        pos = match.end()
        if match.group() == '/*':
            pos = _comment_end(text, pos, _re_comment_mark_str)

cdef bytes _format_bytes(toformat, charset):
    """Return a query with placeholders as bytes in the client character set."""
    if isinstance(toformat, str):
        return toformat.encode(charset)
    if not isinstance(toformat, bytes):
        raise exceptions.ProgrammingError(f"Query should be string or bytes, got {type(toformat)}")
    return toformat

# A longer query is split again each time.
cdef enum: MAX_KEPT_QUERY = 65536

cdef tuple _split_query(bytes query):
    """
    Return the pieces of a UTF-8 query between its positional placeholders, or None if
    _render_params() has to look at them: a placeholder is in protected text, or a piece
    ends with a minus sign.
    """
    cdef list pieces = []
    cdef Py_ssize_t pos = 0, search_pos = 0
    while True:
        match = _re_pos_param.search(query, search_pos)
        if match is None:
            pieces.append(query[pos:])
            return tuple(pieces)
        search_pos = match.end()
        if match.group(1) is None:
            if match.group() == b'/*':
                search_pos = _comment_end(query, search_pos, _re_comment_mark)
            if _re_pos_placeholder.search(query, match.start(), search_pos) is not None:
                return None
            continue
        piece = query[pos:match.start()]
        if piece.endswith(b'-'):
            return None
        pieces.append(piece)
        pos = match.end()

cdef tuple _render_params(bytes toformat, params, quoted, resolve, charset):
    """
    Replace the placeholders of a query. Both client-side quoting and server-side
    parameters use it, but _substitute_params() needs it only for queries that
    _split_query() leaves to it.

    quoted[key] is what replaces a placeholder; key is the key of the dict, or the
    0-based position. If quoted is None, resolve(key) returns it instead. A call for
    every value is slower. Returns the query and the number of placeholders replaced.
    """
    # Copy the query piece by piece, so that the values are not searched again.
    cdef list parts = []
    cdef list ignored = []
    cdef Py_ssize_t pos = 0         # end of the text copied to parts
    cdef Py_ssize_t search_pos = 0  # end of the text searched
    cdef Py_ssize_t used = 0
    cdef bint by_name = isinstance(params, dict)
    # A value that is not a sequence is a single parameter.
    cdef Py_ssize_t available = len(params) if isinstance(params, (list, tuple)) else 1
    cdef bint as_text = codecs.lookup(charset).name != 'utf-8'

    if as_text:
        source = toformat.decode(charset, 'surrogateescape')
        pattern = _re_name_param_str if by_name else _re_pos_param_str
        comment_start, comment_mark = '/*', _re_comment_mark_str
    else:
        source = toformat
        pattern = _re_name_param if by_name else _re_pos_param
        comment_start, comment_mark = b'/*', _re_comment_mark

    used_keys = set()
    while True:
        match = pattern.search(source, search_pos)
        if match is None:
            break
        search_pos = match.end()
        if match.group(1) is None:
            if match.group() == comment_start:
                search_pos = _comment_end(source, search_pos, comment_mark)
            placeholders = _re_name_placeholder if by_name else _re_pos_placeholder
            protected = source[match.start():search_pos]
            ignored.extend(placeholders.findall(_query_bytes(protected, charset)))
            continue
        if by_name:
            """ name based substitution """
            param_key = _query_bytes(match.group(2), charset).decode(charset)
            if param_key not in params:
                raise ValueError('params dictionary did not contain value for placeholder: %s' % param_key)
            used_keys.add(param_key)
            param_val = resolve(param_key) if quoted is None else quoted[param_key]
        else:
            """ position based substitution """
            if used >= available:
                raise ValueError('more placeholders in sql than params available')
            param_val = resolve(used) if quoted is None else quoted[used]
        used += 1
        before = _query_bytes(source[pos:match.start()], charset)
        parts.append(before)
        param_val = ensure_bytes(param_val, charset)
        if before.endswith(b'-') and param_val.startswith(b'-'):
            # A negative number after a minus sign: '--' would start a comment.
            parts.append(b' ')
        parts.append(param_val)
        pos = match.end()
    parts.append(_query_bytes(source[pos:], charset))

    if by_name:
        for key in ignored:
            param_key = key.decode(charset)
            if param_key in params and param_key not in used_keys:
                raise ValueError(
                    'the placeholder for parameter %s is inside a string literal, '
                    'quoted name or comment' % param_key)
    elif ignored and used < available and not (params is None and used == 0):
        # None is a single NULL value, but it is also passed for "no parameters":
        # without a placeholder outside quotes, the query is sent unchanged.
        raise ValueError(
            'a placeholder is inside a string literal, quoted name or comment, and '
            'there are more params than other placeholders; omit params if the '
            'query has no parameters')

    if PYMSSQL_DEBUG == 1 and ignored:
        print(f"_mssql._render_params(): left {len(ignored)} quoted placeholder(s) alone",
              file=sys.stderr)
    return b''.join(parts), used

cdef _substitute_params(toformat, params=NoParams, use_datetime2=False, charset='utf-8',
                        MSSQLConnection conn=None):
    """
    Replace the placeholders of a query with quoted values. The last query of conn is
    split only once.
    """
    cdef bytes query = _format_bytes(toformat, charset)
    cdef tuple pieces
    cdef list parts
    cdef Py_ssize_t pos, count
    if params is NoParams:
        return query
    # Quote all values first, so that an unsupported one always raises.
    quoted = _quote_data(params, use_datetime2, charset)
    if type(quoted) is tuple and charset in ('UTF-8', 'utf-8'):
        if conn is None:
            pieces = _split_query(query)
        elif conn.split_query == query:
            pieces = conn.split_pieces
        else:
            pieces = _split_query(query)
            if len(query) <= MAX_KEPT_QUERY:
                conn.split_query = query
                conn.split_pieces = pieces
        if pieces is not None and len(pieces) <= len(quoted) + 1:
            count = len(pieces) - 1
            parts = []
            for pos in range(count):
                parts.append(pieces[pos])
                parts.append(quoted[pos])
            parts.append(pieces[count])
            return b''.join(parts)
    return _render_params(query, params, quoted, None, charset)[0]

##############################
## Server-Side Parameters   ##
##############################
cdef object _base_value(value):
    """
    Return a str, bytes or bytearray value as an exact str or bytes object, and any
    other value unchanged. Subclasses can override methods, e.g. replace().
    """
    if isinstance(value, str):
        return ''.join((value,))
    if isinstance(value, bytes):
        return b''.join((value,))
    if isinstance(value, bytearray):
        return bytes(value)
    return value

cdef bytes _constant(value):
    """
    Return the SQL constant for NULL or an empty value, None for any other value.

    DB-Library sends a value of length 0 as NULL, and a NULL parameter has a type,
    e.g. nvarchar, which does not fit every column. Both are therefore part of the
    statement. The text is fixed, so it cannot carry SQL.
    """
    if value is None:
        return b'NULL'
    if isinstance(value, (str, bytes, bytearray)) and not _base_value(value):
        if isinstance(value, str):
            return b"N''"
        return b'0x' if isinstance(value, bytearray) else b"''"
    return None

cdef tuple _bind_float(value, value_type):
    """Bind a float; value_type is the type of the parameter, for the error message."""
    # The server closes the connection when it gets an infinite number.
    if not isfinite(value):
        raise ValueError(f"SQL Server has no value for this {value_type.__name__}: "
                         "it is NaN, infinite or too large")
    return b'float', SYBFLT8, struct.pack('=d', value)

cdef int _nvarchar_type(Py_ssize_t units):
    """Return the DB-Library type for text with this number of UTF-16 units."""
    return TDS_NVARCHAR if units <= 4000 else SYBNTEXT

cdef tuple _bind_decimal(value):
    """Bind an exact Decimal as text: that keeps all digits."""
    if not value.is_finite():
        return _bind_float(float('nan'), decimal.Decimal)
    cdef str text = format(value, 'f')
    integer, _, fraction = text.lstrip('-').partition('.')
    cdef Py_ssize_t scale = len(fraction)
    cdef Py_ssize_t precision = max(len(integer.lstrip('0')) + scale, 1)
    if precision > _MAX_DECIMAL_LITERAL_DIGITS:
        if 'E' in str(value):
            # As for the literal: only a float can represent it. A value that is too
            # large even for that becomes infinite.
            return _bind_float(float(value), decimal.Decimal)
        # The server would round the digits after the point, without an error.
        if PYMSSQL_DEBUG == 1:
            print(f"_mssql._bind_decimal(): rejected a Decimal with {precision} digits, "
                  f"{scale} after the point", file=sys.stderr)
        raise ValueError(
            f"The Decimal has {precision} digits, but SQL Server accepts at most "
            f"{_MAX_DECIMAL_LITERAL_DIGITS}; round it first")
    return (f'decimal({precision},{scale})'.encode('ascii'),
            _nvarchar_type(len(text)), text.encode('ascii'))

cdef tuple _bind_str(str value, charset):
    cdef Py_ssize_t units = len(value)
    if units <= 4000 and not value.isascii():
        # Characters outside the BMP take two UTF-16 units.
        units += sum([ch > '\uffff' for ch in value])
    return (b'nvarchar(4000)' if units <= 4000 else b'nvarchar(max)',
            _nvarchar_type(units), value.encode(charset))

cdef tuple _bind_bytes(bytes value, bint is_text):
    """Bind bytes as VARCHAR if is_text is true, else as VARBINARY."""
    cdef bint is_long = len(value) > 8000
    if is_text:
        return ((b'varchar(max)', SYBTEXT, value) if is_long
                else (b'varchar(8000)', SYBVARCHAR, value))
    return ((b'varbinary(max)', SYBIMAGE, value) if is_long
            else (b'varbinary(8000)', SYBVARBINARY, value))

cdef tuple _bind_value(value, use_datetime2, charset):
    """
    Return the SQL type, the DB-Library type and the data, which is never empty, of a
    value that _constant() has no constant for.

    The SQL types are those of the literals of _quote_simple_value(), except that of a
    float, whose literal is a decimal if it is short enough. As there, subclasses are
    bound by their value.
    """
    cdef tuple result
    if isinstance(value, bool):
        result = b'int', SYBINT4, struct.pack('=i', 1 if value else 0)
    elif isinstance(value, float):
        result = _bind_float(value, float)
    elif isinstance(value, int):
        value = int.__index__(value)
        if MIN_INT <= value <= MAX_INT:
            result = b'int', SYBINT4, struct.pack('=i', value)
        else:
            text = int.__repr__(value)
            digits = min(len(text.lstrip('-')), _MAX_DECIMAL_LITERAL_DIGITS)
            result = (f'decimal({digits},0)'.encode('ascii'),
                      _nvarchar_type(len(text)), text.encode('ascii'))
    elif isinstance(value, decimal.Decimal):
        result = _bind_decimal(decimal.Decimal(value))
    elif isinstance(value, uuid.UUID):
        result = b'nvarchar(36)', TDS_NVARCHAR, uuid.UUID.__str__(value).encode('ascii')
    elif isinstance(value, str):
        result = _bind_str(_base_value(value), charset)
    elif isinstance(value, bytearray):
        result = _bind_bytes(_base_value(value), False)
    elif isinstance(value, bytes):
        value = _base_value(value)
        result = _bind_bytes(value, value.isascii() and b'\0' not in value)
    elif isinstance(value, (datetime.date, datetime.time)):
        result = (b'varchar(40)', SYBVARCHAR,
                  _temporal_text(value, use_datetime2).encode(charset))
    else:
        raise ValueError(f"Unsupported parameter type: {type(value)}")
    if PYMSSQL_DEBUG == 1:
        print(f"_mssql._bind_value(): wire type {result[1]}, {len(result[2])} bytes",
              file=sys.stderr)
    return result

cdef tuple _statement_argument(bytes text):
    """
    Return the DB-Library type and data of an argument of sp_executesql that is SQL
    text. It must be Unicode: FreeTDS sends a VARCHAR above 4000 bytes as it is.
    """
    return _nvarchar_type(len(text)), text

cdef str _describe_call(bytes statement, list declarations, list values, charset):
    """Return the text that debug_queries prints for a call of sp_executesql."""
    cdef list lines = [statement.decode(charset, 'replace')]
    for declaration, (wire_type, data) in zip(declarations, values):
        if wire_type == SYBINT4:
            data = struct.unpack('=i', data)[0]
        elif wire_type == SYBFLT8:
            data = struct.unpack('=d', data)[0]
        elif wire_type not in (SYBVARBINARY, SYBIMAGE):
            data = data.decode(charset, 'replace')
        lines.append(f"{declaration.decode('ascii')} = {data!r}")
    return '\n'.join(lines)

cdef tuple _bind_params(toformat, params, use_datetime2, charset, int first):
    """
    Replace the placeholders of a query with parameters of sp_executesql, @__p1 and so
    on; first is the number of the first one. The values never become part of the
    statement, except the constants of _constant().

    Returns the statement, the declarations of the parameters, their (DB-Library type,
    data) pairs and the number of placeholders replaced.
    """
    # first has no default: Cython 3.1 does not pass the value of an optional C
    # argument to nested functions.
    cdef list declarations = []
    cdef list values = []
    cdef dict tokens = {}

    def bind_one(value):
        constant = _constant(value)
        if constant is not None:
            return constant
        sql_type, wire_type, data = _bind_value(value, use_datetime2, charset)
        name = b'@__p%d' % (first + len(values))
        declarations.append(name + b' ' + sql_type)
        values.append((wire_type, data))
        return name

    def resolve(key):
        # The spaces keep the token apart from a word next to the placeholder.
        if key not in tokens:
            value = params[key] if isinstance(params, (dict, list, tuple)) else params
            if isinstance(value, (list, tuple)):
                items = b' , '.join([bind_one(item) for item in value])
                tokens[key] = b' ( ' + items + b' ) ' if items else b' () '
            else:
                tokens[key] = b' ' + bind_one(value) + b' '
        return tokens[key]

    statement, used = _render_params(
        _format_bytes(toformat, charset), params, None, resolve, charset)
    if PYMSSQL_DEBUG == 1:
        print(f"_mssql._bind_params(): {used} placeholders, {len(values)} parameters",
              file=sys.stderr)
    return statement, declarations, values, used

# We'll add these methods to the module to allow for unit testing of the
# underlying C methods.
def quote_simple_value(value, use_datetime2=False, charset='utf-8'):
    """Quote a single value as an SQL literal; exposed for unit tests.

    :meta private:
    """
    return _quote_simple_value(value, use_datetime2, charset)

def quote_data(data, use_datetime2=False, charset='utf-8'):
    """Quote a value, sequence or dict as SQL literals; exposed for unit tests.

    :meta private:
    """
    return _quote_data(data, use_datetime2, charset)

def substitute_params(toformat, params=NoParams, use_datetime2=False, charset='utf-8'):
    """Substitute quoted parameters into a query; exposed for unit tests.

    :meta private:
    """
    return _substitute_params(toformat, params, use_datetime2, charset)

def bind_params(toformat, params, use_datetime2=False, charset='utf-8', first=1):
    """Bind parameters for ``sp_executesql``; exposed for unit tests.

    :meta private:
    """
    return _bind_params(toformat, params, use_datetime2, charset, first)

###########################
## Compatibility Aliases ##
###########################
def connect(*args, **kwargs):
    """Create a :class:`MSSQLConnection`; accepts its arguments.

    Returns:
        MSSQLConnection: The new connection.
    """
    return MSSQLConnection(*args, **kwargs)

#: Deprecated alias of :exc:`MSSQLDatabaseException`.
MssqlDatabaseException = MSSQLDatabaseException
#: Deprecated alias of :exc:`MSSQLDriverException`.
MssqlDriverException = MSSQLDriverException
#: Deprecated alias of :class:`MSSQLConnection`.
MssqlConnection = MSSQLConnection

#####################
## Max Connections ##
#####################
def get_max_connections():
    """Return the maximum number of simultaneous database connections.

    This is the number of connections DB-Library allows to be open at any given
    time. FreeTDS sets it to 4096 (``TDS_MAX_CONN``) when it is initialized.

    Returns:
        int: The current limit.
    """
    return dbgetmaxprocs()

def set_max_connections(int limit):
    """Set the maximum number of simultaneous database connections.

    This is the number of connections DB-Library allows to be open at any given
    time. The FreeTDS default is 4096 (``TDS_MAX_CONN``).

    Args:
        limit (int): The new connection limit.
    """
    dbsetmaxprocs(limit)

def get_dbversion():
    """Return the version of FreeTDS DB-Library as a string.

    This wraps DB-Library's ``dbversion()`` function, e.g. ``"freetds v1.2.5"``.

    Returns:
        str: The DB-Library version string.

    .. versionadded:: 2.2.0
    """
    return dbversion().decode('ascii')

# Before 1.6 bulk_copy() of a decimal to an integer or money column corrupts the memory,
# and before 1.6.5 text for char and varchar columns is not converted to their code page.
cdef tuple MIN_FREETDS_VERSION = (1, 6, 5)

def _check_freetds_version(version):
    """Raise ImportError if a version from get_dbversion() is too old."""
    match = re.match(r'freetds v(\d+)\.(\d+)(?:\.(\d+))?', version)
    if match is None:
        log("_mssql._check_freetds_version() unknown version, not checked")
        return
    if tuple(int(number or 0) for number in match.groups()) < MIN_FREETDS_VERSION:
        log("_mssql._check_freetds_version() FreeTDS is too old")
        raise ImportError("pymssql needs FreeTDS %d.%d.%d or newer, found: %s"
                          % (*MIN_FREETDS_VERSION, version))
    log("_mssql._check_freetds_version() OK")

cdef int init_mssql() except -1:
    _check_freetds_version(get_dbversion())

    if dbinit() == FAIL:
        raise MSSQLDriverException("dbinit() failed")

    dberrhandle(err_handler)
    dbmsghandle(msg_handler)
    return 0

init_mssql()
