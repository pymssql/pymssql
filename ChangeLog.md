# Recent Changes

## Version 2.6.2 - unreleased

### General

- `Connection.bulk_copy()`:

  - An error that interrupts the rows, such as a value that cannot be converted, now
    closes the connection. Before, the next query failed, and each query after it could
    get the results of the query before it.
  - `tablock`, `check_constraints` and `fire_triggers` can be combined. Before, only the
    last of them was used, so `check_constraints=True, fire_triggers=True` did not check
    the constraints.
  - A row with fewer values than the row before it gets NULL for the missing ones. Before,
    memory that was already free was sent, or the copy failed.
  - Copying no rows, or `batch_size=0`, no longer fails with "Unknown error".
  - Other threads can run while a row is sent. Before, a copy that waited for a lock held
    by another connection of the same process could freeze the process.
  - `elements` that use the same connection, such as one of its cursors, raise
    `InterfaceError`.
  - Rows that are dictionaries raise `TypeError`. Before, the names of the columns were
    stored instead of the values.
  - With TDS 7.2 and older, looking up the column types no longer waits for other sessions
    that have created a table and not committed yet. Before, two such copies could fail
    with a deadlock (error 1205).
  - An `int` that does not fit in 64 bits raises `MSSQLDriverException` instead of
    `OverflowError`.

- `MSSQLStoredProcedure`:

  - Using it after its connection was closed raises `MSSQLDriverException` instead of
    crashing Python.
  - `bind()` raises `MSSQLDriverException` for a positional parameter after a `SQLINTN` or
    `SQLBITN` one that was left out because its value is `None`. Before, the procedure got
    the value in the place of the one left out.
  - `bind(None, SQLINTN, null=True)` and `null=True` with `SQLBITN` send NULL. Before,
    `null` was ignored.
  - Names of parameters can have characters other than ASCII. A NUL character in the name
    of a procedure or parameter raises `MSSQLDriverException` instead of ending the name.
  - `bind()` sends a `datetime.time` as `TIME` instead of text, and raises `TypeError` if
    it has a time zone. Before, the time zone was dropped, and an output parameter with an
    input value returned text. `TEXT`, `NTEXT` and `XML` parameters do not accept `TIME`;
    pass a string to them.
  - An `int` that does not fit in 64 bits raises `MSSQLDriverException` instead of
    `OverflowError` for `SQLINT8`.
  - A value for `SQLUUID` that is not a `uuid.UUID` raises `TypeError` instead of
    `AttributeError`.

- `Cursor.callproc()`:

  - `datetime.time`, `uuid.UUID` and subclasses of the supported types, such as
    `enum.IntEnum`, are accepted, also by `output()`.
  - An `int` that does not fit in 64 bits is sent as `decimal`, up to 38 digits. Before,
    it raised `OverflowError`.
  - If the server refuses `None` for a binary parameter, the error explains what to do.
  - `output()` with a value that is not a type, such as `output('int')`, raises
    `InterfaceError` instead of `UnboundLocalError`.

- `MONEY`, `SMALLMONEY` and long `DECIMAL` values are read faster. The results are the
  same. The undocumented function `_mssql.remove_locale()` is removed.

## Version 2.6.1 - 2026-12-30 - Mikhail Terekhov

### General

- `Connection.bulk_copy()` accepts `datetime.time` for `TIME` columns (#1052). It raises
  `TypeError` for other columns and for a time with a time zone.

- Stored procedures: a long input value of a `str` or `bytes` output parameter no longer
  overwrites memory, which could crash Python. Values longer than 255 are no longer cut,
  and results are cut to 4000 characters or 8000 bytes instead of 255.

- `MSSQLStoredProcedure.bind()`: results of `SQLTEXT` and `SQLIMAGE` output parameters are
  no longer mixed up with the results of other output parameters.

- Stored procedures no longer change these values without an error:

  - A `datetime` keeps its time zone and its microseconds, whatever `use_datetime2` is. It
    is sent as `DATETIME2` or `DATETIMEOFFSET` instead of text.
  - With `SET DATEFORMAT dmy`, or a language that uses it, the day and the month of a
    `date` or `datetime` are no longer swapped in `DATETIME` and `SMALLDATETIME`
    parameters.
  - A string is no longer cut at the first NUL character.
  - An empty string or binary result is returned as `''` or `b''` instead of `None`.

  Because of this, `varchar` parameters get dates like `2024-05-06 10:20:01.1234560`,
  `sql_variant` parameters get a date type instead of text, `text`, `ntext` and `xml`
  parameters no longer accept dates, and `output(datetime, value)` and
  `output(date, value)` return a `datetime` or `date` instead of text. Before TDS 7.3
  dates are still sent as text, and `DATETIME` parameters reject a UTC offset other than
  zero and values that are not in whole milliseconds.

- Add `convert_charset` to `pymssql.connect()` and `_mssql.connect()`. With
  `convert_charset=False` text is decoded with `charset`, as before 2.5.0. Use it if a
  Sybase server reports another character set than the one the stored text is in, e.g.
  `iso_1` for KOI8-R text, which 2.5.0 and 2.6.0 return as wrong characters (#1051).

## Version 2.6.0 - 2026-12-28 - Mikhail Terekhov

### General

- FreeTDS 1.6.5 or newer is required; `import pymssql` raises `ImportError` with an older
  version. The wheels are not affected: they contain FreeTDS 1.6.7. With older versions
  `Connection.bulk_copy()` corrupted the memory if a `Decimal` was copied to an integer or
  money column, and stored non-ASCII text wrong in `char`, `varchar` and `text` columns.

- Add `server_side_params` to `pymssql.connect()` and `_mssql.connect()`, and as a
  property of the connections. With `server_side_params=True`, `execute()` and
  `executemany()` send the parameters separately from the SQL text, through
  `sp_executesql`, instead of quoting them. The default is `False`. Some queries
  behave differently; see "Server-side parameters" in the examples.

- Support strict encryption (TDS 8.0) of SQL Server 2022 and newer with
  `encryption='strict'`. The certificate of the server is always checked in this
  mode. The wheels may need `ca file` or `SSL_CERT_FILE` for this; see the FAQ.

- `tds_version` and `tds_version_tuple` of `_mssql.MSSQLConnection` report TDS
  8.0. They were `None` if strict encryption was set in `freetds.conf`, and
  `callproc()` failed on such a connection.

- Document that `tds_version='8.0'` means TDS 7.1 without `encryption='strict'`.

- Reading `Cursor.lastrowid` of a closed cursor raises `InterfaceError`. It used to
  crash the interpreter. With a closed connection it used to raise `AttributeError`.

- `Cursor.executemany()` raises `InterfaceError` if the driver fails, as `execute()`
  does. It used to raise `_mssql.MSSQLDriverException` unless *batch_size* was 1.

- Fix `encryption='default'`, which failed with "DBSETLENCRYPTION() failed" since
  2.4.3. It means the same as `None`: `freetds.conf` or the FreeTDS default applies.

- `Cursor.fetchall()` and `Cursor.fetchmany()` read rows in blocks of up to 256 and
  release the GIL once per block instead of several times per row. They are faster, and
  several threads can fetch at the same time without waiting at every row.

- `Connection.bulk_copy()` and `Cursor.callproc()` accept every `Decimal` that SQL Server
  can store. A value that Python prints with an exponent, such as `Decimal('1E+3')` or
  `Decimal('0.0000001')`, and one with 34 to 38 digits used to fail. `bulk_copy()` sent
  undefined data for them, so it could also store a wrong number without an error. A value
  that is not finite or has more than 38 digits now raises `_mssql.MSSQLDriverException`
  in `bulk_copy()` and `InterfaceError` in `callproc()`.

- Decimal, money, date, time and text values are converted faster, and `fetchone()` does
  less work for each row.

- `execute()` and `executemany()` quote parameters faster, and do not search the same
  query for placeholders again if it is executed several times in a row.

- `Connection.bulk_copy()` converts decimal, date, time and text values faster.

- Connecting takes two requests to the server fewer: the database is not selected again if
  the login has selected it already, and no cancel request is sent after setting the
  default connection properties.

- The Linux and macOS wheels are compiled with optimization (`-O2`). FreeTDS in these
  wheels, and the extension modules in the Linux wheels, used to be compiled without it.
  Thanks to Alex Glass.

- Benchmarks of 2.5.0 and of this version with pymssqlbench. Fetching many rows is 2.5 to
  5.1 times as fast, and inserting 1.1 to 1.5 times. Large binary values take the same
  time. "Server-side" is this version with `server_side_params=True`:

  | Benchmark                                   | 2.5.0 (ms) | 2.6.0 (ms) | Speedup | Server-side (ms) | Speedup |
  |---------------------------------------------|-----------:|-----------:|--------:|-----------------:|--------:|
  | Connect                                     |       1.59 |       1.35 |   1.18x |             1.35 |   1.18x |
  | `SELECT 1`, `fetchall()`                    |      0.150 |      0.141 |   1.06x |            0.138 |   1.09x |
  | 10,000 mixed rows, `fetchall()`             |       47.2 |       12.2 |   3.85x |             12.4 |   3.81x |
  | 10,000 mixed rows, `fetchone()`             |       47.0 |       18.7 |   2.51x |             18.9 |   2.49x |
  | 10,000 mixed rows, `fetchmany(100)`         |       46.7 |       12.4 |   3.76x |             12.4 |   3.78x |
  | 10,000 rows of one integer, `fetchall()`    |       8.93 |       1.74 |   5.15x |             1.76 |   5.07x |
  | 1,000 rows of 51 columns, `fetchall()`      |       31.2 |       8.64 |   3.62x |             8.75 |   3.57x |
  | 100 binary values of 64 KB, `fetchall()`    |       13.5 |       13.5 |   1.00x |             15.0 |   0.90x |
  | Insert 1,000 rows, `execute()`              |        225 |        197 |   1.14x |              186 |   1.21x |
  | Insert 1,000 rows, `executemany()`          |        224 |        197 |   1.14x |              188 |   1.19x |
  | Insert 1,000 rows, `executemany()`, batches |       62.8 |       42.6 |   1.47x |             48.4 |   1.30x |
  | Insert 10,000 rows, `bulk_copy()`, batches  |        339 |        306 |   1.11x |              307 |   1.10x |

  "Batches" means `batch_size=50`. Larger batches change two results. With 10,000 rows in
  one batch `bulk_copy()` takes 37 ms, and 67 ms in 2.5.0. With `batch_size=1000` and
  server-side parameters `executemany()` takes 69 ms, and 47 ms without them: FreeTDS is
  slow if a call has many parameters. About 400 per call, here 50 rows, work well.

  Both speedups are relative to 2.5.0. Only the `execute()` and `executemany()` inserts
  have parameters, so other differences between the two modes are measurement noise.

  Median times of 12 runs on one computer with SQL Server 2019 and Python 3.12. Both
  versions were compiled with the same options and FreeTDS 1.6.7, so the effect of the
  optimized wheels is not included.

## Version 2.5.0 - 2026-12-26 - Mikhail Terekhov

### General

- Security: a negative number substituted right after a minus sign, as in
  `stock-%s` with `-1`, no longer starts an SQL comment. The query used to get
  `stock--1`, which dropped the rest of the line, for example a `WHERE` clause.
  With a string parameter later on the same line this allowed SQL injection. The
  query now gets `stock- -1`. Queries with a space after the minus sign were not
  affected. Reported by Zackary Loevseth.

- Security: `executemany()` with a query that ends in a `--` comment, as in
  `INSERT INTO t VALUES (%s) -- audit`, no longer puts the next query of a batch
  into that comment. Rows were lost without an error, and a string parameter with a
  newline allowed SQL injection. The queries of a batch are now joined with a newline
  and `;`. Only calls with *batch_size* or `arraysize` above 1 were affected.

- Security: `executemany()` no longer batches a query with an unterminated string
  literal, quoted name or `/*` comment, so the server always rejects it. In a batch
  the next query could end the open text, and its string parameters could then be
  executed. Only calls with *batch_size* or `arraysize` above 1 were affected.

- Security: a query parameter whose type is a subclass of `str`, `bytes`,
  `int`, `float` or `decimal.Decimal` is quoted by its value. Methods
  overridden by the subclass, such as `replace()` or `__str__()`, used to
  change the SQL and could put the text outside the quotes. This also makes
  `markupsafe.Markup` and members of `class E(int, Enum)` work as parameters.

- The documentation of *encryption* was wrong: `'request'`, which is also the
  default, encrypts only the login and not the queries and results, unless the
  server requires encryption. It now also says that the certificate of the server
  is not checked unless `ca file` is set in `freetds.conf`.

- Server error messages are `str`, decoded with the connection charset
  (#289). This applies to `args` of `pymssql` exceptions and to `args`,
  `text`, `srvname` and `procname` of `_mssql.MSSQLDatabaseException`.
  `MSSQLDatabaseException.message` no longer shows the text as `b'...'`.
  `srvname` and `procname` keep their values: they used to point into
  buffers of the connection, which later messages overwrite and `close()`
  frees.

  Compatibility note: these values used to be `bytes`. Remove any
  `.decode()` calls on them.

- The user name and password are encoded in the client character set given to
  FreeTDS. A password with a character such as `§` failed to log in when that
  was not UTF-8 (#626).

- An empty `charset` means `UTF-8`. Every query used to fail on such a
  connection.

- A `charset` name of 100 bytes or more raises `ValueError`. It used to be
  copied without its terminating NUL, and FreeTDS read past the end of the
  buffer.

- A connect that raises before reaching the server frees its login record. An
  unknown `charset` or `tds_version`, or a user name or password the
  charset cannot encode, used to leak it.

- `_mssql.test_err_handler()` is removed. It was an undocumented helper for
  the tests.

- Document how date and time query parameters are sent and converted (#889).

  Compatibility note: since 2.4.8 the UTC offset of `zoneinfo` zones is sent,
  so using such a datetime with a DATETIME or SMALLDATETIME column fails with
  error 241 or 295. The offset used to be lost for some zones, and the query
  worked. Convert the value to the time zone of the column and remove its
  `tzinfo`.

- `Connection.commit()` starts a new transaction when it fails because the
  server has already rolled the transaction back. The call still raises
  `OperationalError`, but later commits work. They used to fail until
  `rollback()` was called (#747).

- Add `_mssql.MSSQLConnection.execute_many()`, an alias of `executemany()`
  named like the other `execute_*` methods (#904).

- `Connection.autocommit(True)` no longer fails with error 3903 when the server
  has already rolled the transaction back, e.g. after a conversion error (#296).
  `rollback()` no longer fails in this case if the server language is not
  English. Both also work after an uncommittable transaction (error 3998).

- Accept IPv6 addresses without a port as the server name: `'::1'` and
  `'[::1]'`. The *port* argument is added to them, as to other names (#642).

  Compatibility note: `'::1:1433'` used to mean port 1433 of `::1`. It is now
  read as an address; write `'[::1]:1433'`.

- A port after a comma in the server name, `'SQLHOST,5000'`, works as
  documented. Such a name used to fail to connect.

- Add the `packet_size` parameter to `pymssql.connect()` and
  `_mssql.connect()`. SQL Server limits a query to 65,535 packets, so larger
  packets allow larger queries (#627, #805).

- Stored procedure calls no longer fail with "Unknown error" for non-ASCII strings
  longer than 4000 bytes in UTF-8, and no longer truncate input arguments longer
  than 8000 bytes with older FreeTDS versions (#275). Non-ASCII strings longer than
  4000 characters need TDS 7.2 or later. Output parameters keep their limits.

  Compatibility note: such non-ASCII strings are now sent as Unicode, so SQL Server
  rejects XML in them that declares an encoding like `windows-1252`, as it does
  for shorter strings. A non-ASCII string longer than 4000 characters is an error
  for a `sql_variant` parameter.

- A `callproc()` that fails because of an argument, for example one of an
  unsupported type, no longer breaks the next `callproc()` on the connection.

- `callproc()` raises `pymssql.InterfaceError` for a parameter of an unsupported
  type and other driver errors, as documented.

  Compatibility note: it used to raise `_mssql.MSSQLDriverException`, which is not
  a `pymssql.Error`.

- Output parameters and the return status of a stored procedure that returns rows
  are available after `Cursor.nextset()` has returned `None`: read them from
  the new attribute `Cursor.proc_params` and from `Cursor.returnvalue`. The
  server sends them after the rows, so the result of `callproc()` still
  has the values that were passed (#714, #746). `execute()` and
  `executemany()` reset both attributes to `None`.

  Compatibility note: until then `Cursor.returnvalue` and the result of
  `_mssql.MSSQLStoredProcedure.execute()` are `None`. They used to be 0,
  whatever the procedure returned.

- `DatabaseError` and its subclasses have the attributes `number`,
  `severity`, `state`, `server`, `procedure`, `line` and `messages`.
  `messages` has the errors the server reported for the operation, not only the
  one that was raised, as far as they arrived before the rest of the operation was
  cancelled. `args` is unchanged, and `__cause__` is the `_mssql` exception
  (#45, #1041).

- A message handler (`_mssql.MSSQLConnection.set_msghandler()`) with a `msgno`
  parameter gets the message number (#1041). A handler that raises an exception no
  longer hides the error of the server.

- A pickled `_mssql.MSSQLDatabaseException` keeps its attributes. They used to
  be reset to zero or `None` when it was unpickled.

- Placeholders inside string literals, quoted names and comments are not replaced
  by query parameters, so `"... LIKE '%summary%' AND id < %s"` works (#424).

  Compatibility note: a query that relied on the replacement, such as
  `execute("SELECT '%d'", (5,))` or `execute("EXEC('SELECT %d')", (5,))`, now
  raises `ValueError`. Remove the quotes around the placeholder; pymssql quotes
  values itself. There is no error if a named parameter is also used outside
  quotes: `'id-%(x)s'` is then sent unchanged. Nor is there one for
  `params=None` without a placeholder outside quotes: the query is sent unchanged.

- `pymssql.output(decimal.Decimal)` works without a starting value. It used to
  fail with DB-Library error 20113. The result is exact for `decimal` and
  `numeric` parameters, but a `money` result is rounded to 2 decimals and a
  `float` result to 6 digits. To avoid that use
  `pymssql.output(Decimal, Decimal('0.0000'))` for `money`, which sends 0 instead
  of NULL, and `pymssql.output(float)` for `float`.

- `_mssql.MSSQLStoredProcedure.bind()` with `output=True` and `null=True` no
  longer rounds the result of a `SQLDECIMAL` or `SQLNUMERIC` parameter to an
  integer.

  Compatibility note: if the procedure declares the parameter as `float`, the
  result now has 6 digits, so 1234567.891 is returned as 1234570 instead of 1234568.
  Use `SQLFLT8` for such parameters. `execute()` now raises
  `MSSQLDriverException` if the result is not a finite number, for example because
  the procedure declares the parameter as `varchar` and returns `'abc'`. The
  procedure has run by then, and the other output values are stored.

- `Cursor.callproc()` resets `Cursor.description`. If the call failed, it used to
  describe the result of the previous query.

- `Cursor.callproc()` sets `Cursor.rowcount` and `Cursor.rownumber` like
  `Cursor.execute()` does. They used to keep the values of the previous query.

- bulk_copy(): store empty strings and empty binary values as empty instead of
  NULL. Thanks to josham.

- `bulk_copy()` lets the server resolve the table name when it looks up
  Unicode and identity columns. The lookup used to find nothing, without an
  error, for names such as `dbo.#t`, `"#t"` and `dbo . orders`, and for
  tables in another database (`otherdb.dbo.orders`). Text in Unicode columns
  was then garbled and identity values were not kept (follow-up to #1021).
  Thanks to Alex Glass.

- `bulk_copy()` no longer garbles text in tables with dropped columns or
  hidden period columns. In the latter, dates sent as text could also be stored
  as different dates. Thanks to Alex Glass.

- `bulk_copy()` raises `ProgrammingError` if it cannot determine the
  columns of the table. On SQL Server versions before 2012, names with
  spaces around the dots (e.g. `dbo . orders`) now raise this error.
  Previously, the copy could succeed but store incorrect data. Use
  `dbo.orders` instead. Thanks to Alex Glass.

- `bulk_copy()` accepts `datetime.date` for DATE columns across the
  full year range (1 to 9999). `callproc()` also accepts `datetime.date`.
  Thanks to Alex Glass.

- Behaviour change: `bulk_copy()` raises `TypeError` for mismatched
  dates and datetimes rather than implicitly converting them. Pass an aware
  datetime for DATETIMEOFFSET and a naive datetime for DATETIME, DATETIME2
  or SMALLDATETIME. For character columns, supply a string. Thanks to Alex Glass.

- DATETIME2 and DATETIMEOFFSET preserve microseconds up to the column scale.
  DATETIME rounds to the nearest 1/300 second. Out-of-range values and
  SMALLDATETIME values with seconds or microseconds raise `ValueError`.
  Before TDS 7.3, DATE, DATETIME2 and DATETIMEOFFSET use ISO text, rounded to
  the column scale. Thanks to Alex Glass.

- `bulk_copy()` checks dates and datetimes in sequences before sending
  rows. Iterators are checked as they are consumed; with autocommit enabled,
  an error can leave earlier batches committed. Thanks to Alex Glass.

- With `use_datetime2=True`, `callproc()` sends datetimes with microseconds.

  Compatibility note: DATETIME and SMALLDATETIME parameters accept only whole
  milliseconds, so other values now fail with error 8114. They used to be
  truncated. `execute()` already fails for every datetime sent to these types
  with this option.

- `_mssql.MSSQLStoredProcedure.bind()` raises `TypeError` for a
  `datetime.datetime` with `SQLDATE`. It used to drop the time.

- Behaviour change: with no initial value, `pymssql.output(datetime.date)`
  now declares the parameter as DATE and returns a `datetime.date` instead
  of a `datetime.datetime`. If the procedure's output parameter is DATETIME,
  the time part is lost; use `pymssql.output(datetime.datetime)` to keep it.
  Below TDS 7.3, which has no DATE type, the parameter is still declared as
  DATETIME and returns a `datetime.datetime`.

  With an initial date, `pymssql.output(datetime.date, value)` sends the
  date as text and returns a `str` for both DATE and DATETIME parameters.
  Thanks to Alex Glass.

- Fetching rows and `bulk_copy()` are faster, most of all for strings.

- Importing pymssql no longer turns the global interpreter lock (GIL) on in
  free-threaded Python: the extension modules are built with the Cython directive
  `freethreading_compatible`. As before, two threads must not use the same
  connection at the same time; see "Can I use pymssql with threads?" in the FAQ.

- A query no longer fails with `TypeError` if another thread removes the callback
  with `set_wait_callback(None)` while the query runs.

## Version 2.4.8 - 2026-12-13 - Mikhail Terekhov

### General

- Update FreeTDS to 1.6.3.

- The query timeout (`timeout` in `pymssql.connect()`,
  `MSSQLConnection.query_timeout`) now applies to its own connection only.
  It used to be set for the whole process, so changing it on one connection
  changed it on all of them. `login_timeout` is still process-wide.

- Each failed connect reports its own error. Concurrent failing connects
  could report another thread's error text, or "Unknown error", and a failed
  connect could report the error number and severity of an earlier, more
  severe failure.

- The DB-Library error and message handlers find their connection directly
  instead of scanning all open connections under a lock for every message.

  Compatibility note: a connection that is dropped without `close()` is now
  freed by the garbage collector, which closes it. It used to stay open until
  the process ended.

- Fix the UTC offset sent for time zone aware datetimes in query parameters
  and DATETIMEOFFSET values. The offset was cut out of the zone name, so
  `zoneinfo` zones such as Europe/Paris produced an invalid literal and
  zones such as America/Sao_Paulo silently lost their offset. Offsets that
  are not a whole number of minutes now raise `ValueError`.

- `MSSQLStoredProcedure.bind()` and `Cursor.callproc()` send the value
  bound to an `int`, `bigint`, `smallint`, `tinyint`, `bit`, `real`
  or `float` output parameter instead of NULL, as they already did for
  `varchar` and `decimal` (fixes #597). Bind `None` to send NULL. The
  value of a `uniqueidentifier` output parameter is sent only if FreeTDS
  supports `DBSETLCHARCONV`, older versions can't send it and NULL is still
  sent. Thanks to dirtyvanity and Frediano Ziglio.

  Compatibility note: code that bound a placeholder such as `0` to an
  output parameter used to send NULL and now sends that value, so a procedure
  that tests `IF @param IS NULL` can take a different branch. Bind `None`
  to keep the old behaviour.

- An `int` or `bit` output parameter bound to `None` (`SQLINTN`,
  `SQLBITN`, or `pymssql.output(bool)` in `callproc()`) is sent as NULL
  instead of being left out, which made the server report a missing
  parameter or shifted later positional parameters. Thanks to dirtyvanity.

- `tinyint`, `smallint` and `bit` parameters are passed to FreeTDS in
  their exact size, so their values are right on big-endian platforms, and
  out-of-range `tinyint` and `smallint` values raise
  `MSSQLDriverException` instead of being silently truncated. Any non-zero
  integer bound to a `bit` is sent as 1 (`256` used to be sent as 0).
  Thanks to dirtyvanity.

- Let FreeTDS convert character data if it supports `DBSETLCHARCONV`.
  bulk_copy() now converts strings to the encoding of `char`, `varchar`
  and `text` columns instead of storing them encoded in the connection
  charset. It fails if the column cannot represent them. Thanks to Frediano
  Ziglio.

- If FreeTDS does the conversion the connection always uses UTF-8 to exchange
  data with it, so strings are not limited by the `charset` parameter. It is
  still used to decode queries, table names and stored procedure parameters
  passed as bytes. `_mssql.MSSQLConnection.charset` returns `UTF-8` and
  the text of the server messages is encoded in UTF-8. Thanks to Frediano
  Ziglio.

- `_mssql.MSSQLConnection.max_query_size`, used by `executemany()` to
  split batches, now defaults to the server's batch limit for the negotiated
  packet size instead of a fixed 127 MiB. Batches near the limit are no
  longer dropped by the server with small packets, and larger packets allow
  larger batches.

- Terminate the message, server name and procedure name buffers in the
  DB-Library message handler; a message that filled its buffer could be read
  past its end.

- The `TypeError` raised for a `SQLDATE` value that is not a
  `datetime.date` shows the type of the value instead of the literal text
  `{type(value)}`. Thanks to Alex Glass.

### Documentation

- The API reference (`docs/ref/pymssql.rst`, `docs/ref/_mssql.rst`) is now
  generated from Google-style docstrings in the `.pyx` sources by
  cython-sphinx-plugin and `sphinx.ext.napoleon`. `help()`, the `.pyi` stubs
  and the web pages now show the same text; a test keeps the stubs in sync.

- Building the docs requires Sphinx >= 9.0.4, cython-sphinx-plugin >= 1.6.2 and
  sphinx_rtd_theme >= 3.1.0 (Python >= 3.11).

- Corrected reference facts: the default maximum number of connections is 4096,
  not 25; the keyword argument of `MSSQLStoredProcedure.bind()` is
  `param_name`, not `name`; TDS version 7.4 is supported; `Connection` is
  created by `pymssql.connect()`, and its documented constructor signature was
  wrong; there is no `StandardError` exception, `Warning` and `Error` derive
  from `Exception`.

### Internals

- Each test session runs in its own temporary database, so test runs no
  longer clear the configured database or block each other. If the login
  cannot CREATE DATABASE, the tests fall back to the configured database with
  a warning.
- The tests run in parallel with `pytest -n auto` and no longer need
  internet access; the full suite is much faster.
- Wheel tests run with pytest-xdist; gevent and psutil are installed only from
  binary wheels, and the macOS jobs cache the OpenSSL and FreeTDS builds.

## Version 2.4.7 - 2026-12-04 - Mikhail Terekhov

### General

- bulk_copy(): look up nvarchar and identity columns for bracketed,
  `tempdb..`-qualified and bytes temp table names (follow-up to #1021).
  thanks to amgcc.
- Update FreeTDS to 1.5.22 for wheels, which matches wildcard certificate
  names when validating the server certificate. Thanks to ralsina.
- Update OpenSSL to 4.0.4 for WinARM and 4.1.1 for AMD64.

## Version 2.4.6 - 2026-10-26 - Mikhail Terekhov

### General

- Switch to MacOS-14 for building wheels
- bulk-copy(): fix case of temp tables (fixes #1021), thanks amgcc

## Version 2.4.5 - 2026-10-19 - Mikhail Terekhov

### General

- Add native Windows arm64 wheel builds, thanks to knightmare2600
- bulk-copy(): preserve supplied identity values (fixes #814)
- bulk_copy(): encode Unicode for nvarchar bulk copy (fix #725,#917)

## Version 2.4.4 - 2026-10-09 - Mikhail Terekhov

### General

- Fixed unicode encoding problem #854 & #1000·thanks to maprangnaveya

## Version 2.4.3 - 2026-10-05 - Mikhail Terekhov

### General

- Render Decimal parameters without scientific notation PR #1019·thanks to aminghadersohi
- Apply FreeTDS encryption level per connection (closes #924)

## Version 2.4.2 - 2026-09-26 - Mikhail Terekhov

### General

- Fix deadlock in err_handler (#1002), thanks to sergiopmscope.

## Version 2.4.1 - 2026-09-07 - Mikhail Terekhov

### General

- Fix socket resource leak on failed connections (#1002), thanks to gintsmurans.
- Enable free-threaded Python 3.14 wheel builds (#1004).
- Add wheels for Python 3.15 (PR #1016), thanks to edgarrmondragon.

## Version 2.4.0 - 2026-08-31 - Mikhail Terekhov

### General

- Update license information in pyproject.toml, thanks to ecederstrand (PR #1003).
- Update win-iconv to 0.0.10.
- Fix datetime conversion for BCP operations and build on Windows (PR #1015).
- Update to latest OpenSSL version on Windows (currently 4.0.2).
- Update FreeTDS to 1.5.19 for wheels.

## Version 2.3.13 - 2026-02-13 - Mikhail Terekhov

### General

- Fix type stubs with generics, overloads, and corrected types, thanks to jacks0n.

## Version 2.3.12 - 2026-02-10 - Mikhail Terekhov

### General

- Update manylinux base image to manylinux_2_28 to fix CVE-2023-0464, thanks to grgalex@ba.uoa.gr.

## Version 2.3.11 - 2025-12-30 - Mikhail Terekhov

### General

- Drop build of MacOS-13 wheels (The macOS-13 based runner images are now retired on GitHub).

### Internals

- Bump actions/upload-artifacts and actions/download-artifacts.
- Update psutil requirement to <7.2.2 for testing wheels.
- Improve executemany to get every batch result and check for the total query size (for #952).

## Version 2.3.10 - 2025-11-30 - Mikhail Terekhov

### General

- Add get_cur_db() method to MSSQLConnection, thanks to  jnahmias (PR #979).

## Version 2.3.9 - 2025-11-06 - Mikhail Terekhov

### General

- Fix build with Cython-3.2.0, thanks to mkeener (PR #977).

## Version 2.3.8 - 2025-10-11 - Mikhail Terekhov

### General

- Build Python 3.14 wheels, thanks to Edgar Ramírez Mondragón (PR #964).

## Version 2.3.7 - 2025-07-10 - Mikhail Terekhov

### General

- Allow to specify openssl dependency on macos, thanks to dwt (PR #934).

## Version 2.3.6 - 2025-06-28 - Mikhail Terekhov

### General

- Build manylinux wheels using manylinux2014 image.

## Version 2.3.5 - 2025-06-24 - Mikhail Terekhov

### General

- Build ARM wheels for MacOS (closes #612, #727, #731, #763, #768, #822, #882).
- Fix Windows wheels build (closes #930, #931).
- Make mssql cython 3.1.0 compatible, thanks to Timotheus Bachinger (closes #937, #939, #945, #946, #948).
- Fix manylinux1 build for Cython-3.1.0.
- Fix sqlalchemy.orm.exc.MappedAnnotationError in tests, thanks to Timotheus Bachinger.

### Internals

- Use cibuildwheel in GitHub Actions.

## Version 2.3.4 - 2025-04-01 - Mikhail Terekhov

### General

- Update packaging to fix metadata, thanks to AbigailColwell.

## Version 2.3.3 - 2025-03-31 - Mikhail Terekhov

### General

- Update FreeTDS to 1.4.26.
- Add py.typed which marks pymssql as suporting typechecks, thanks Niklas Mertsch (closes #925).

## Version 2.3.2 - 2024-11-20 - Mikhail Terekhov

### General

- Update FreeTDS to 1.4.23.
- Build wheels for Python-3.13 on Windows and MacOS.

### Internals

- Fix build wheels for Python-3.13 on Windows.
- Drop build in actions for Python 3.6, 3.7 and 3.8.
- Add build in actions for Python-3.13.
- Workaround setuptools-74.0 changes.

## Version 2.3.1 - 2024-08-25 - Mikhail Terekhov

### General

- Fix SP returning NULL (closes #441).
- Update FreeTDS to 1.4.22 (closes #895).
- Require Cython>3.0.10.
- Add python 3.13 Linux wheels (closes #900).
- Drop manylinux2010 wheels.
- Drop 3.7 and 3.8 wheels on MacOS.
- Drop 3.6 wheels on Linux.

## Version 2.3.0 - 2024-04-06 - Mikhail Terekhov

### General

- Add python 3.12 support (fix #851). Thanks to Raphael Jacob.
- Update FreeTDS to 1.4.10.
- Add read_only parameter for connection.
- Add encryption parameter to connect.
- Add use_datetime2 parameter to connect.
- Use utf-8 for connection properties.
- Implement batching in executemany based on optional batch_size parameter.
  with default equal arraysize cursor attribute (closes #332, #462).
- Build aarch64 wheels. Thanks to Jun Tang.
- Build musllinux wheels.
- Some documentation fixes. Thanks to Casey Korver and Quentin LEGAY.
- FAQ update: #877.
- Add stubs  (closes #767).
- Fix DBAPI-2.0 compliance - DataError must be a subclass of DatabaseError.
- Fix DBAPI-2.0 compliance: rename `batchsize` cursor attribute to `arraysize`.
- Implement DATETIMEOFFSET handling for stored procedures.
- Implement DATETIMEOFFSET handling for insert and select queries (fixes #649).
- Return instance of datetime.datetime on select from SQLDATETIM4, SQLDATETIME, SQLDATETIME2 columns (closes #662, #695, #792, #844).

### Bug fixes

- Fix SQLDATETIME2 handling in convert_python_value().
- Use four digits for the year in SP args binding (fix #454).
- Fix convert_python_value to work with datetime.date. Thanks to Testsr.
- Check if C compiler is installed if check for clock_gettime fails (fix #825).
- Add missing `charset` parameter in the `_substitute_params` method when
  calling `ensure_bytes` (fix #650). Thans to Andrey Yuroshev.
- Fix empty, zero or None parameter substitution. (fix #609).

### Internals

- Add tests for fetchall(), fetchmany(), fetchone() and next() with SP.
- Add test for #134.
- Require Cython>3.0.7.
- Use Cython 3 for compilation.
- Use docker image for MSSQL2019 as a default for tests.
- Take FreeTDS version for PyPI wheels from pyproject.toml.
- Check sdist with twine.
- Use OpenSSL-1.1.1.2100 for Windows x86 wheels. Thanks to PrimozGodec (fixes #839).
- Use OpenSSL-3.1.1 for Windows x64 wheels (FreeTDS build fails with OpenSSL-3.2.1).
- Add SQLTIME and SQLDATETIME2 to convert_python_value.
- Use dbanydatecrack() function instead of dbdatecrack().
- Replace DEF with cdef enum for buffer array size (compatibility with Cython 3).
- Remove references to tox. Thanks to Christoph Wegener.
- Update readthedocs configuration.
- Add tests for timeout in wait callback (#305).
- Clean up some legacy FreeTDS shims.
- Add tests for tds_version parameter.
- Move check for clock_gettime to dev/ccompiler.py.
- Remove some Python2 remnants.
- Move FreeTDS version from workflow files to pyproject.toml.
- Move exceptions into separate module.
- Use strftime for date & time conversion.
- Simplify parameters quoting.
- Add tests for _quote_simple_value.

## Version 2.2.11 - 2023-12-03  - Mikhail Terekhov

### General

- Use FreeTDS-1.4.9 for official wheels on PyPi.
- Add workflow for aarch64 wheel. Thanks to juntangc (fix #692, #759, #791, #819, #826, #858).
- Add datetime.date to SQLDATE conversion.
- Add encription parameter to connect (fix  #797).

### Bug fixes

- Fix version parsing in development.
- Add missing `charset` parameter when formatting query (fix #650).
- Use four digits for the year in SP args binding (fix #454).
- Fix convert_python_value to work with datetime.date (fix #811).

## Version 2.2.10 - 2023-10-20  - Mikhail Terekhov

### General

- Publish Linux wheels for Python-3.12

## Version 2.2.9 - 2023-10-13  - Mikhail Terekhov

### General

- Use FreeTDS-1.4.3 for official wheels on PyPi (fix #847).
- Build wheels for Python-3.12. Thanks to Raphael Jacob (fix #851, #855).
- Use manylinux_2_28 instead of manylinux_2_24 when building wheels in GitHub actions.
- Fix build with OpenSSL on Windows. Thanks to PrimozGodec (fix #839).

## Version 2.2.8 - 2023-07-30  - Mikhail Terekhov

### General

- Compatibility with Cython. Thanks to matusvalo (Matus Valo) (fix #826).

## Version 2.2.7 - 2022-11-15  - Mikhail Terekhov

### General

- Build wheels for Python-3.6 (fix 787).

## Version 2.2.6 - 2022-11-12  - Mikhail Terekhov

### General

- Build wheels for Python-3.11.
- Use FreeTDS-1.3.13 for official wheels on PyPi.
- Fix build on Alpine Linux (fix #762).
- Fill in result description in cursor.callproc (fix #772).
- Add explicit link to krb5 (fix #776), thanks to James Coder.
- Some small doc fixes, thanks to guillaumep and Logan Elandt.

## Version 2.2.5 - 2022-04-12  - Mikhail Terekhov

### General

- Added bytes and bytearray to support bulk_copy types, thanks to steve-strickland (#756).
- Use FreeTDS-1.3.9 for official wheels on PyPi.
- Enable krb5 in Linux wheels, this time for real (#754).

## Version 2.2.4 - 2022-01-23 - Mikhail Terekhov

### General

- Build wheels for Python-3.10 on Linux.
- Fix include paths in setup.py.

## Version 2.2.3 - 2021-12-21 - Mikhail Terekhov

### General

- Build wheels for Python-3.10.
- Use FreeTDS-1.3.4 for official wheels on PyPi.
- Enable krb5 in Linux wheels (#734).
- Fix UnicodeEncodeError for non-ascii database name (#484).
- Fix pymssql.Binary (#504).
- On macOS check for FreeTDS in homebrew prefix when building.
- Some documentation changes.

## Version 2.2.2 - 2021-07-24 - Mikhail Terekhov

### General

- Use FreeTDS-1.3 for official wheels on PyPi.
- On macOS use delocate to bundle dependencies when building wheels.
- Some documentation changes.

## Version 2.2.1 - 2021-04-15 - Mikhail Terekhov

### General

- Publish Linux wheels for the all supported platforms.
  manylinux1 wheels are not compatible with modern glibc and OpenSSL.
- Add readthedocs configuration file.

## Version 2.2.0 - 2021-04-08 - Mikhail Terekhov

### General

- Add Python-3.9 to the build and test matrix.
- Drop support for Python2 and Python3 < 3.6.
- Use FreeTDS-1.2.18 for official wheels on PyPi.

### Features

- Support bulk copy (#279). Thanks to Simon.StJG (PR-689).
- Wheels on PyPI link FreeTDS statically.
- Wheels on PyPI linked against OpenSSL.
- Convert pymssql to a package. **Potential compatibility issue:** projects using
  low level *_mssql* module need to import it from *pymssql* first.

### Bug fixes

- Fixed a deadlock caused by a missing release of GIL (#540), thanks to
  filip.stefanak (PR-541) and Juraj Bubniak (PR-683).
- Prevents memory leak on login failure. Thanks to caogtaa and Simon.StJG (PR-690).
- Fix check for TDS version (#652 and #669).
- Documentation fixes. Thanks to Simon Biggs, Shane Kimble, Simon.StJG and Dale Evans.

### Internals

- Introduce script dev/build.py to build FreeTDS and pymssql wheels.
- Simplify setup.py, introduce environment variables to select FreeTDS includes
  and libraries.

## Version 2.1.5 - 2020-09-17 - Mikhail Terekhov

### General

- Revert deprecation

- Support Python-3.8. Update tests for Python-3.8 compatibility.

- Use correct language level for building Cython extension.

- Fix FreeTDS version checks. Add check for version 7.4.

- Use Github Actions for building wheels for Linux, macOS and Windows.

- Drop bundled FreeTDS-0.95 binaries.

- Unless some critical bug is discovered, this will be the last release with Python2
  support.

## Version 2.1.4 - 2018-08-28 - Alex Hagerman

### General

- Drop support for versions of FreeTDS older than 0.91.

- Add Python 3.7 support

- Drop Python 3.3 support

### Features

- Support for new in SQL Server 2008 `DATE`, `TIME` and `DATETIME2` data
  types (GH-156). The following conditions need to be additionally met so
  values of these column types can be returned from the database as their
  native corresponding Python data types instead of as strings:

  - Underlying FreeTDS must be 0.95 or newer.
  - TDS protocol version in use must be 7.3 or newer.

  Thanks Ed Avis for the implementation. (GH-331)

### Bug fixes

- Fix `tds_version`  `_mssql` connection property value for TDS version.
  7.1 is actually 7.1 and not 8.0.

## Version 2.1.3 - 2016-06-22 - Ramiro Morales

- We now publish Linux PEP 513 manylinux wheels on PyPI.
- Windows official binaries: Rollback changes to Windows binaries we had
  implemented in pymssql 2.1.2; go back to using:

  - A statically linked version of FreeTDS (v0.95.95)
  - No SSL support

## Version 2.1.2 - 2016-02-10 - Ramiro Morales

> **Attention:** Windows users: You need to download and install additional DLLs
>
> pymssql version 2.1.2 includes a change in the official Windows binaries:
> FreeTDS isn't statically linked as it happened up to release 2.1.1, as that
> FreeTDS copy lacked SSL support.
>
> Please see <http://pymssql.org/en/latest/freetds.html#windows> for futher
> details.
>
> We are trying to find a balance between security and convenience and will
> be evaluating the situation for future releases. Your feedback is greatly
> welcome.

### Features

- Add ability to set TDS protocol version from pymssql when connecting to SQL
  Server. For the remaining pymssql 2.1.x releases its default value will be 7.1
  (GH-323)

- Add Dockerfile and a Docker image and instructions on how to use it (GH-258).
  This could be a convenient way to use pymssql without having to build stuff.
  See <http://pymssql.readthedocs.org/en/latest/intro.html#docker>
  Thanks Marc Abramowitz.

- Floating point values are now accepted as Stored Procedure arguments
  (GH-287). Thanks Runzhou Li (Leo) for the report and Bill Adams for the
  implementation.

- Send pymssql version in the appname TDS protocol login record field when the
  application doesn't provide one (GH-354)

### Bug fixes

- Fix a couple of very common causes of segmentation faults in presence of
  network a partition between a pymssql-based app and SQL Server (GH-147,
  GH-271) Thanks Marc Abramowitz. See also GH-373.

- Fix failures and inconsistencies in query parameter interpolation when
  UTF-8-encoded literals are present (GH-185). Thanks Bill Adams. Also, GH-291.

- Fix `login_timeout` parameter of `pymssql.connect()` (GH-318)

- Fixed some cases of `cursor.rowcont` having a -1 value after iterating
  over the value returned by pymssql cursor `fetchmany()` and `fetchone()`
  methods (GH-141)

- Remove automatic treatment of string literals passed in queries that start
  with `'0x'` as hexadecimal values (GH-286)

- Fix build fatal error when using Cython >= 0.22 (GH-311)

### Internals

- Add Appveyor hosted CI setup for running tests on Windows (GH-347)

- Travis CI: Use newer, faster, container-based infrastructure. Also, test
  against more than one FreeTDS version.

- Make it possible to build official release files (sdist, wheels) on Travis &
  AppVeyor.

## Version 2.1.1 - 2014-11-25 - Ramiro Morales

### Features

- Custom message handlers (GH-139)

  The DB-Library API includes a callback mechanism so applications can provide
  functions known as *message handlers* that get passed informative messages
  sent by the server which then can be logged, shown to the user, etc.

  `_mssql` now allows you to install your own *message handlers* written in
  Python. See the `_msssql` examples and reference sections of the
  documentation for more details.

  Thanks Marc Abramowitz.

- Compatibility with Azure

  It is now possible to transparently connect to [SQL Server instances]
  accessible as part of the [Azure] cloud services.

  > **Note:** If you need to connect to Azure make sure you use FreeTDS 0.91 or
  > newer.

- Customizable per-connection initialization SQL clauses (both in `pymssql`
  and `_mssql`) (GH-97)

  It is now possible to customize the SQL statements sent right after the
  connection is established (e.g. `'SET ANSI_NULLS ON;'`). Previously
  it was a hard-coded list of queries. See the `_mssql.MSSQLConnection`
  documentation for more details.

  Thanks Marc Abramowitz.

- Added ability to handle instances of `uuid.UUID` passed as parameters for
  SQL queries both in `pymssql` and `_mssql`. (GH-209)

  Thanks Marat Mavlyutov.

- Allow using [SQL Server autocommit mode] from `pymssql` at connection
  opening time. This allows e.g. DDL statements like `DROP DATABASE` to be
  executed. (GH-210)

  Thanks Marat Mavlyutov.

- Documentation: Explicitly mention minimum versions supported of Python (2.6)
  and SQL Server (2005).

- Incremental enhancements to the documentation.

[SQL Server instances]: http://www.windowsazure.com/en-us/services/sql-database/
[Azure]: https://www.windowsazure.com/
[SQL Server autocommit mode]: http://msdn.microsoft.com/en-us/library/ms187878%28v=sql.105%29.aspx

### Bug fixes

- Handle errors when calling Stored Procedures via the `.callproc()` pymssql
  cursor method. Now it will raise a DB-API `DatabaseException`; previously
  it allowed a `_mssql.MSSQLDatabaseException` exception to surface.

- Fixes in `tds_version` `_mssql` connections property value

  Made it work with TDS protocol version 7.2. (GH-211)

  The value returned for TDS version 7.1 is still 8.0 for backward
  compatibility (this is because such feature got added in times when
  Microsoft documentation labeled the two protocol versions that followed 7.0
  as 8.0 and 9.0; later it changed them to 7.1 and 7.2 respectively) and will
  be corrected in a future release (2.2).

- PEP 249 compliance (GH-251)

  Added type constructors to increase compatibility with other libraries.

  Thanks Aymeric Augustin.

- pymssql: Made handling of integer SP params more robust (GH-237)

- Check lower bound value when convering integer values from to Python to SQL
  (GH-238)

### Internals

- Completed migration of the test suite from nose to py.test.

- Added a few more test cases to our suite.

- Tests: Modified a couple of test cases so the full suite can be run against
  SQL Server 2005.

- Added testing of successful build of documentation to Travis CI script.

- Build process: Cleanup intermediate and ad-hoc anciliary files (GH-231,
  GH-273)

- setup.py: Fixed handling of release tarballs contents so no extraneous files
  are shipped and the documentation tree is actually included. Also, removed
  unused code.

## Version 2.1.0 - 2014-02-25 - [Marc Abramowitz](<http://marc-abramowitz.com/>)

### Features

- Sphinx-based documentation (GH-149)

  Read it online at <http://pymssql.org/>

  Thanks, Ramiro Morales!

  See:

  - <https://github.com/pymssql/pymssql/pull/149>
  - <https://github.com/pymssql/pymssql/pull/162>
  - <https://github.com/pymssql/pymssql/pull/164>
  - <https://github.com/pymssql/pymssql/pull/165>
  - <https://github.com/pymssql/pymssql/pull/166>
  - <https://github.com/pymssql/pymssql/pull/167>
  - <https://github.com/pymssql/pymssql/pull/169>
  - <https://github.com/pymssql/pymssql/pull/174>
  - <https://github.com/pymssql/pymssql/pull/175>

- "Green" support (GH-135)

  Lets you use pymssql with cooperative multi-tasking systems like
  gevent and have pymssql call a callback when it is waiting for a
  response from the server. You can set this callback to yield to
  another greenlet, coroutine, etc. For example, for gevent, you could
  do:

  ```python
  def wait_callback(read_fileno):
      gevent.socket.wait_read(read_fileno)

  pymssql.set_wait_callback(wait_callback)
  ```

  The above is useful if you're say, running a gunicorn server with the
  gevent worker. With this callback in place, when you send a query to
  SQL server and are waiting for a response, you can yield to other
  greenlets and process other requests. This is super useful when you
  have high concurrency and/or slow database queries and lets you use
  less gunicorn worker processes and still handle high concurrency.

  See <https://github.com/pymssql/pymssql/pull/135>

- Better error messages.

  E.g.: For a connection failure, instead of:

  ```text
  pymssql.OperationalError: (20009, 'Net-Lib error during Connection
  refused')
  ```

  the dberrstr is also included, resulting in:

  ```text
  pymssql.OperationalError: (20009, 'DB-Lib error message 20009,
  severity 9:\nUnable to connect: Adaptive Server is unavailable or
  does not exist\nNet-Lib error during Connection refused\n')
  ```

  See:
  - <https://github.com/pymssql/pymssql/pull/151>

  In the area of error messages, we also made this change:

  execute: Raise ColumnsWithoutNamesError when as_dict=True and missing
  column names (GH-160)

  because the previous behavior was very confusing; instead of raising
  an exception, we would just return row dicts with those columns
  missing. This prompted at least one question on the mailing list
  (<https://groups.google.com/forum/?fromgroups#!topic/pymssql/JoZpmNZFtxM>),
  so we thought it was better to handle this explicitly by raising an
  exception, so the user would understand what went wrong.

  See:
  - <https://github.com/pymssql/pymssql/pull/160>
  - <https://github.com/pymssql/pymssql/pull/168>

- Performance improvements

  You are most likely to notice a difference from these when you are
  fetching a large number of rows.

  - Reworked row fetching (GH-159)

    There was a rather large amount of type conversion occuring when
    fetching a row from pymssql. The number of conversions required have
    been cut down significantly with these changes.
    Thanks Damien, Churchill!

    See:
    - <https://github.com/pymssql/pymssql/pull/158>
    - <https://github.com/pymssql/pymssql/pull/159>

  - Modify get_row() to use the CPython tuple API (GH-178)

    This drops the previous method of building up a row tuple and switches
    to using the CPython API, which allows you to create a correctly sized
    tuple at the beginning and simply fill it in. This appears to offer
    around a 10% boost when fetching rows from a table where the data is
    already in memory.
    Thanks Damien, Churchill!

    See:
    - <https://github.com/pymssql/pymssql/pull/178>

- MSSQLConnection: Add `with` (context manager) support (GH-171)

  This adds `with` statement support for MSSQLConnection in the `_mssql`
  module -- e.g.:

  ```python
  with mssqlconn() as conn:
      conn.execute_query("SELECT @@version AS version")
  ```

  We already have `with` statement support for the `pymssql` module.
  See:

  - <https://github.com/pymssql/pymssql/pull/171>

- Allow passing in binary data (GH-179)

  Use the bytesarray type added in Python 2.6 to signify that this is
  binary data and to quote it accordingly. Also modify the handling of
  str/bytes types checking the first 2 characters for b'0x' and insert
  that as binary data.
  See:

  - <https://github.com/pymssql/pymssql/pull/179>

- Add support for binding uuid.UUID instances to stored procedures input
  params (GH-143)
  Thanks, Ramiro Morales!

  See:
  - <https://github.com/pymssql/pymssql/pull/143>
  - <https://github.com/pymssql/pymssql/commit/1689c83878304f735eb38b1c63c31e210b028ea7>

- The version number is now stored in one place, in pymssql_version.h
  This makes it easier to update the version number and not forget any
  places, like I did with pymssql 2.0.1

  - See <https://github.com/pymssql/pymssql/commit/fd317df65fa62691c2af377e4661defb721b2699>

- Improved support for using py.test as test runner (GH-183)

  - See: <https://github.com/pymssql/pymssql/pull/183>

- Improved PEP-8 and pylint compliance

### Bug Fixes

- GH-142 ("Change how `*.pyx` files are included in package") - this
  should prevent pymssql.pyx and _mssql.pyx from getting copied into the
  root of your virtualenv. Thanks, @Arfrever!

  - See: <https://github.com/pymssql/pymssql/issues/142>

- GH-145 ("Prevent error string growing with repeated failed connection
  attempts.")

  See:

  - <https://github.com/pymssql/pymssql/issues/145>
  - <https://github.com/pymssql/pymssql/pull/146>

- GH-151 ("err_handler: Don't clobber dberrstr with oserrstr")

  - <https://github.com/pymssql/pymssql/pull/151>

- GH-152 ("_mssql.pyx: Zero init global `last_msg_*` vars")
  See: <https://github.com/pymssql/pymssql/pull/152>

- GH-177 ("binary columns sometimes are processed as varchar")
  Better mechanism for pymssql to detect that user is passing binary
  data.

  See: <https://github.com/pymssql/pymssql/issues/177>

- buffer overflow fix (GH-182)

  - See: <https://github.com/pymssql/pymssql/pull/181>
  - See: <https://github.com/pymssql/pymssql/pull/182>

- Return uniqueidentifer columns as uuid.UUID objects on Python 3

See [ChangeLog.old] for older history...

[ChangeLog.old]: https://github.com/pymssql/pymssql/blob/master/ChangeLog.old
