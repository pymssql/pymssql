from cpython cimport bool
from .sqlfront cimport DBPROCESS, BYTE, RETCODE

cdef void log(char *, ...)
cdef void validate_bcp_dates(object rows, object column_ids, dict column_types) except *

cdef struct _mssql_parameter_node:
    _mssql_parameter_node *next
    BYTE                  *value

cdef class _RowBlock

cdef class MSSQLConnection:

    # class property variables
    cdef bint _connected
    cdef int _rows_affected
    cdef int _query_timeout
    cdef char *_charset
    cdef bint _charset_is_utf8
    cdef int _max_query_size
    cdef bool use_datetime2
    cdef bint _server_side_params
    cdef bool encode_utf16
    cdef bool send_uuid_output
    cdef object _input_charset

    # class internal variables
    cdef DBPROCESS *dbproc
    # The dbtds() code of the TDS version negotiated at login, which is fixed for
    # the life of the connection; 0 if not connected.
    cdef int dbtds_version
    # Whether that version is known and has no DATE, TIME, DATETIME2 and
    # DATETIMEOFFSET types.
    cdef bint before_tds_7_3
    # The MSSQLStoredProcedure prepared last; only compared, never dereferenced.
    cdef void *prepared_call
    # Whether bulk_copy() reads rows from the application, which must not use the
    # connection meanwhile.
    cdef bint bcp_active
    # Whether the server waits for more rows of a bulk copy. No other request can be
    # sent then, and dbcancel() does not help.
    cdef bint bcp_open
    # The number of values in the last row of the bulk copy; their columns stay bound.
    cdef int bcp_bound
    # Counts queries and procedure calls, to tell whose results are current.
    # select_db() is not counted: it fails while results are pending and keeps them.
    cdef unsigned long request_count
    # Whether the last query was sent by run_with_params().
    cdef bint _sent_by_rpc
    # The id of the last INSERT if run_with_params() sent it: SCOPE_IDENTITY() in a
    # later query does not see it.
    cdef object _identity
    # Whether the identity property returns _identity.
    cdef bint _identity_by_rpc
    # Whether the server has yet to send it, and the request_count of that call.
    cdef bint _identity_pending
    cdef unsigned long _identity_request
    cdef int last_msg_no
    cdef int last_msg_severity
    cdef int last_msg_state
    cdef int last_msg_line
    cdef int last_dbresults
    cdef int num_columns
    #: bool: If true, every query is printed to stderr after formatting and
    #: quoting, just before it is sent to *SQL Server*. This can help if you
    #: suspect problems with formatting or quoting.
    cdef public bint debug_queries
    cdef char *last_msg_str
    cdef char *last_msg_srv
    cdef char *last_msg_proc
    cdef list messages
    cdef tuple column_names
    cdef tuple column_types
    # Rows that were read, but not returned because a value before them could not be
    # converted. None most of the time.
    cdef _RowBlock unread
    # The last query with quoted parameters, and the result of _split_query() for it.
    cdef bytes split_query
    cdef tuple split_pieces

    cdef object msghandler
    cdef bint msghandler_takes_number

    cpdef cancel(self)
    cdef void clear_metadata(self)
    cdef save_error(self)
    cdef void restore_error(self)
    cdef object convert_db_value(self, BYTE *, int, int)
    cdef int convert_python_value(self, object value, BYTE **, int*, int*) except -1
    cpdef execute_query(self, query, params=?)
    cpdef execute_non_query(self, query, params=?)
    cpdef execute_row(self, query, params=?)
    cpdef execute_scalar(self, query, params=?)
    cdef next_row(self, int)
    cdef fetch_next_row(self, int, int)
    cdef list fetch_rows(self, Py_ssize_t limit, int row_format)
    cdef input_to_client(self, value)
    cdef format_and_run_query(self, query_string, params=?, bint encoded=?)
    cdef run_with_params(self, bytes statement, list declarations, list values)
    cdef _executemany_params(self, query_string, seq_of_parameters, batch_size)
    cdef format_sql_command(self, format, params=?)
    cdef receive_identity(self)
    cdef save_identity(self)
    cdef get_result(self)
    cdef get_row(self, int, int)

    cpdef set_msghandler(self, object handler)

    cdef bcp_init(self, object)
    cdef bcp_hint(self, BYTE * value, int valuelen)
    cdef bcp_keep_identity(self)
    cdef bcp_bind(self, object value, int is_none, int column_db_type, int position, BYTE **data)
    cdef bcp_batch(self)
    cpdef bcp_sendrow(self, object element, object column_ids, dict column_types, dict column_scales)
    cdef bcp_done(self)


# A value of a row in a _RowBlock.
cdef struct _Cell:
    BYTE   *in_place  # Where a long value is; NULL if it was copied.
    size_t offset     # Where the copy is in _RowBlock.values.
    int    type
    int    length
    bint   is_null

cdef class _RowBlock:
    cdef _Cell *cells
    cdef char *values
    cdef size_t capacity
    cdef Py_ssize_t num_rows
    cdef int num_columns
    cdef Py_ssize_t max_rows
    cdef Py_ssize_t next_row  # The first row that was not converted yet.
    cdef RETCODE rtc          # What dbnextrow() returned last.
    # The error that came after the rows; see MSSQLConnection.save_error(). None if
    # there is none, or if it is still in the connection.
    cdef tuple error

    cdef void read(self, MSSQLConnection conn, Py_ssize_t max_rows) noexcept nogil
    cdef convert(self, MSSQLConnection conn, int row_format, list rows, Py_ssize_t limit)

cdef class MSSQLRowIterator:
    cdef MSSQLConnection conn
    cdef int row_format

cdef class MSSQLStoredProcedure:
    cdef MSSQLConnection conn
    cdef DBPROCESS *dbproc
    cdef char *procname
    cdef int param_count
    cdef bool had_positional
    # Whether a positional parameter was left out because its value is None.
    cdef bint skipped_positional
    cdef list output_indexes
    cdef list lob_output_indexes
    cdef set decimal_outputs
    cdef readonly object _return_status
    cdef unsigned long request_id
    cdef dict params
    cdef _mssql_parameter_node *params_list
