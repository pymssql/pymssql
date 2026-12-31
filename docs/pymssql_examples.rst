====================
``pymssql`` examples
====================

Example scripts using ``pymssql`` module.

Basic features (strict DB-API compliance)
=========================================

::

    from os import getenv
    import pymssql

    server = getenv("PYMSSQL_TEST_SERVER")
    user = getenv("PYMSSQL_TEST_USERNAME")
    password = getenv("PYMSSQL_TEST_PASSWORD")

    conn = pymssql.connect(server, user, password, "tempdb")
    cursor = conn.cursor()
    cursor.execute("""
    IF OBJECT_ID('persons', 'U') IS NOT NULL
        DROP TABLE persons
    CREATE TABLE persons (
        id INT NOT NULL,
        name VARCHAR(100),
        salesrep VARCHAR(100),
        PRIMARY KEY(id)
    )
    """)
    cursor.executemany(
        "INSERT INTO persons VALUES (%d, %s, %s)",
        [(1, 'John Smith', 'John Doe'),
         (2, 'Jane Doe', 'Joe Dog'),
         (3, 'Mike T.', 'Sarah H.')])
    # you must call commit() to persist your data if you don't set autocommit to True
    conn.commit()

    cursor.execute('SELECT * FROM persons WHERE salesrep=%s', 'John Doe')
    row = cursor.fetchone()
    while row:
        print("ID=%d, Name=%s" % (row[0], row[1]))
        row = cursor.fetchone()

    conn.close()

Connecting using Windows Authentication
=======================================

When connecting using Windows Authentication, this is how to combine the
database's hostname and instance name, and the Active Directory/Windows Domain
name and the username. This example uses
`raw strings <https://docs.python.org/3/reference/lexical_analysis.html#string-and-bytes-literals>`_
(``r'...'``) for the strings that contain a backslash.

::

    conn = pymssql.connect(
        host=r'dbhostname\myinstance',
        user=r'companydomain\username',
        password=PASSWORD,
        database='DatabaseOfInterest'
    )

Iterating through results
=========================

You can also use iterators instead of while loop.

::

    conn = pymssql.connect(server, user, password, "tempdb")
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM persons WHERE salesrep=%s', 'John Doe')

    for row in cursor:
        print('row = %r' % (row,))

    conn.close()

.. note:: Iterators are a pymssql extension to the DB-API.

Important note about Cursors
============================

A connection can have only one cursor with an active query at any time.
If you have used other Python DBAPI databases, this can lead to surprising
results::

    c1 = conn.cursor()
    c1.execute('SELECT * FROM persons')

    c2 = conn.cursor()
    c2.execute('SELECT * FROM persons WHERE salesrep=%s', 'John Doe')

    print( "all persons" )
    print( c1.fetchall() )  # shows result from c2 query!

    print( "John Doe" )
    print( c2.fetchall() )  # shows no results at all!

In this example, the result printed after ``"all persons"`` will be the
result of the *second* query (the list where ``salesrep='John Doe'``)
and the result printed after "John Doe" will be empty.  This happens
because the underlying TDS protocol does not have client side cursors.
The protocol requires that the client flush the results from the first
query before it can begin another query.

(Of course, this is a contrived example, intended to demonstrate the
failure mode.  Actual use cases that follow this pattern are usually
much more complicated.)

Here are two reasonable workarounds to this:

- Create a second connection.  Each connection can have a query in
  progress, so multiple connections can execute multiple conccurent queries.

- use the fetchall() method of the cursor to recover all the results
  before beginning another query::

    c1.execute('SELECT ...')
    c1_list = c1.fetchall()

    c2.execute('SELECT ...')
    c2_list = c2.fetchall()

    # use c1_list and c2_list here instead of fetching individually from
    # c1 and c2

Rows as dictionaries
====================

Rows can be fetched as dictionaries instead of tuples. This allows for accessing
columns by name instead of index. Note the ``as_dict`` argument.

::

    conn = pymssql.connect(server, user, password, "tempdb")
    cursor = conn.cursor(as_dict=True)

    cursor.execute('SELECT * FROM persons WHERE salesrep=%s', 'John Doe')
    for row in cursor:
        print("ID=%d, Name=%s" % (row['id'], row['name']))

    conn.close()

.. note::
    The ``as_dict`` parameter to ``cursor()`` is a pymssql extension to the
    DB-API.

In some cases columns in a result set do not have a name.
In such a case if you specify ``as_dict=True`` an exception will be raised::

    >>> cursor.execute("SELECT MAX(x) FROM (VALUES (1), (2), (3)) AS foo(x)")
    Traceback (most recent call last):
      File "<stdin>", line 1, in <module>
      File "pymssql.pyx", line 426, in pymssql.Cursor.execute (pymssql.c:5828)
        raise ColumnsWithoutNamesError(columns_without_names)
    pymssql.ColumnsWithoutNamesError: Specified as_dict=True and there are columns with no names: [0]

To avoid this exception supply a name for all such columns -- e.g.::

    >>> cursor.execute("SELECT MAX(x) AS [MAX(x)] FROM (VALUES (1), (2), (3)) AS foo(x)")
    >>> cursor.fetchall()
    [{'MAX(x)': 3}]


Using the ``with`` statement (context managers)
===============================================

You can use Python's ``with`` statement with connections and cursors. This
frees you from having to explicitly close cursors and connections.

::

    with pymssql.connect(server, user, password, "tempdb") as conn:
        with conn.cursor(as_dict=True) as cursor:
            cursor.execute('SELECT * FROM persons WHERE salesrep=%s', 'John Doe')
            for row in cursor:
                print("ID=%d, Name=%s" % (row['id'], row['name']))

.. note::
    The context manager personality of connections and cursor is a pymssql
    extension to the DB-API.

Server-side parameters
======================

.. versionadded:: 2.5.1

By default pymssql quotes the parameters of a query and puts them into the SQL text. With
``server_side_params=True`` it sends them separately, through the system procedure
``sp_executesql``. The server then never reads a value as SQL::

    conn = pymssql.connect(server, user, password, database, server_side_params=True)
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM persons WHERE salesrep = %s', ('John Doe',))

It applies to ``execute()`` and ``executemany()``. The placeholders stay the same. The
server can also reuse the plan of a query that is run again with other values. A query
without placeholders is sent as before.

The option needs TDS 7.2 or later. It can be changed for some queries only::

    conn.server_side_params = False
    try:
        cursor.execute('CREATE TABLE #found (id INT DEFAULT %d)', (0,))
    finally:
        conn.server_side_params = True

Some queries behave differently with the option on:

* A temporary table created by a query with parameters is dropped when the query ends,
  and a ``SET`` option set by it is restored. Create the table in a query without
  parameters. ``USE`` stays in effect.
* A query with parameters that begins a transaction without ending it, or ends one that
  was begun before, fails with error 266. Use ``commit()``, ``rollback()`` or a query
  without parameters.
* Parameters are allowed only where SQL Server accepts a variable. ``CREATE TABLE``,
  ``KILL``, a column number in ``ORDER BY`` and ``TOP`` without parentheses do not accept
  one. Write ``TOP (%d)``. The arguments of XML methods such as ``.value()`` must be
  literals, so a placeholder there gives error 8172.
* A literal number is required in ``ROWS n PRECEDING``, in ``OPTION (MAXDOP n)`` and in
  the length of a type, such as ``varchar(n)``. A placeholder there gives error 102.
  Turn the option off for such a query, as shown above. ``OFFSET`` and ``FETCH NEXT``
  accept a placeholder.
* ``CREATE PROCEDURE``, ``CREATE FUNCTION`` and ``CREATE VIEW`` fail with error 156 if the
  query has parameters. Turn the option off for them as well.
* Every placeholder is a parameter of its own, so an expression that occurs twice is not
  the same expression for the server. This gives error 8120::

    cursor.execute('SELECT a + %s FROM t GROUP BY a + %s', (1, 1))

  Use one named placeholder twice instead::

    cursor.execute('SELECT a + %(n)s FROM t GROUP BY a + %(n)s', {'n': 1})

  The same applies to ``SELECT DISTINCT`` with the expression in ``ORDER BY``, which gives
  error 145.

* A ``float`` is sent as an SQL ``FLOAT``, not as a decimal number. ``SELECT %s`` returns
  a ``float`` instead of a ``Decimal``, the operator ``%`` fails with error 402, and
  storing the value in a ``DECIMAL`` or text column can round it differently: ``1.005``
  becomes ``1.00`` instead of ``1.01`` in a ``DECIMAL(10,2)`` column. Pass a ``Decimal``
  where the exact value matters.
* ``SELECT ... INTO`` creates wide columns for ``str`` and ``bytes`` values. A non-empty
  ``str`` of up to 4000 characters gives ``nvarchar(4000)``. Non-empty ``bytes`` of up to
  8000 bytes give ``varchar(8000)`` if they are ASCII text, else ``varbinary(8000)``. Use
  a ``CAST`` to set the type::

    cursor.execute('SELECT CAST(%s AS nvarchar(50)) AS name INTO persons_copy', ('John',))
* A ``Decimal`` without a fraction is a ``DECIMAL``, not an ``INT``. This matters for a
  division, for example.
* A ``Decimal`` with more than 38 digits raises :exc:`ValueError` instead of error 1007
  from the server. ``Decimal(0.1)`` has 55 digits; use ``Decimal('0.1')`` or round it.
* A query can have at most 2098 parameters, or 2097 if it contains ``INSERT`` or
  ``MERGE``. Every value of a list for ``IN`` is a parameter. ``executemany()`` splits its
  batches to stay within the limit. ``NULL`` and empty values do not count.
* The names ``@__p1``, ``@__p2`` and so on, and ``@__id``, are reserved. Do not declare
  variables with these names.
* The server keeps a plan for each combination of parameter types. The type of a
  ``Decimal`` depends on its number of digits, so such a query can have several plans.
  ``None`` and empty values are part of the SQL text, so rows that have them in different
  places need separate plans too.
* After :meth:`!execute_non_query` of :mod:`_mssql` with several statements,
  ``rows_affected`` differs. After two ``UPDATE`` statements it is the count of the last
  one, not of the first. After an ``UPDATE`` followed by a ``SELECT`` it is -1.

Use ``cursor.lastrowid`` to get the identity value of an inserted row, or
``OUTPUT inserted.id`` in the ``INSERT``.

.. warning::

    ``SELECT SCOPE_IDENTITY()`` in a query of its own does not see an ``INSERT`` with
    server-side parameters. It returns ``NULL`` or, without any error, the value of an
    earlier ``INSERT``. Read it in the same query as the ``INSERT``. ``@@ROWCOUNT`` in the
    next query is wrong as well.

``lastrowid`` is ``None`` if the query runs ``RETURN``, or if the ``INSERT`` also returns
rows and another query is run before they are read. ``SELECT IDENTITY(...) INTO`` does not
change it after an ``INSERT`` with server-side parameters.

With SQLAlchemy, pass the option in ``connect_args``::

    engine = sqlalchemy.create_engine(url, connect_args={'server_side_params': True})

* Tables with ``implicit_returning=False`` read the new key with ``SCOPE_IDENTITY()`` in a
  query of its own, so it is missing or wrong. In SQLAlchemy 2.1, set
  ``engine.dialect.scope_identity_must_be_embedded = True``. In 2.0, pass
  ``use_scope_identity=False`` to ``create_engine()``; this reads ``@@IDENTITY``, which is
  wrong if a trigger inserts into another table with an identity column.
* Use the same object for an expression that occurs twice, for example in ``SELECT`` and
  ``GROUP BY``. Two equal expressions such as ``func.coalesce(t.c.a, 'x')`` get different
  parameters, which gives error 8120.

Dates and times as query parameters
===================================

``execute()`` does not send a date or time to the server as a typed value. It writes
the value into the SQL as a quoted string, or sends the same text as a parameter if
``server_side_params`` is on:

=================================================  ==========================================
Python value                                       Text in the SQL
=================================================  ==========================================
``datetime`` without a time zone                   ``'2024-03-29 01:02:03.123'``
``datetime`` with a UTC offset of zero             ``'2024-03-29 01:02:03.123'``
``datetime`` with any other UTC offset             ``'2024-03-29 01:02:03.123145-05:00'``
``date``                                           ``'2024-03-29'``
``time``                                           ``'01:02:03.123145'``
=================================================  ==========================================

The first two are sent with microseconds if the connection was opened with
``use_datetime2=True`` or the value is a ``pymssql.datetime2``.

``DATETIME`` and ``SMALLDATETIME`` do not accept text with microseconds, so such a value
fails with error 241 or 295, even if its microseconds are zero. Convert it to
``DATETIME2`` first::

    conn = pymssql.connect(server, user, password, database, use_datetime2=True)
    cursor = conn.cursor()
    value = datetime(2024, 3, 29, 1, 2, 3, 123456)

    # "created" is a DATETIME column.
    cursor.execute('INSERT INTO orders (created) VALUES (%s)', (value,))  # error 241
    cursor.execute('INSERT INTO orders (created) VALUES (CAST(%s AS DATETIME2))', (value,))

SQL Server then converts the string to the type it is used with: the type of the column
it is inserted into, or of the column or expression it is compared with. The result
depends on that type:

==================================  =======================================================
Type                                What happens to ``'2024-03-29 01:02:03.123145-05:00'``
==================================  =======================================================
``DATETIMEOFFSET``                  The time and the offset are kept.
``DATETIME2``, ``DATE``, ``TIME``   The offset is ignored, the clock time is not changed.
``DATETIME``, ``SMALLDATETIME``     The conversion fails, with error 241 or 295.
==================================  =======================================================

A string without an offset gets the offset ``+00:00`` when it is converted to
``DATETIMEOFFSET``.

``GETDATE()`` returns a ``DATETIME``, so comparing it with a value that is sent with an
offset fails. Use ``SYSDATETIMEOFFSET()``, which has an offset::

    from datetime import datetime
    from zoneinfo import ZoneInfo

    value = datetime(2024, 3, 29, 1, 2, 3, tzinfo=ZoneInfo('America/Chicago'))

    cursor.execute('SELECT 1 WHERE %s < GETDATE()', (value,))            # error 241
    cursor.execute('SELECT 1 WHERE %s < SYSDATETIMEOFFSET()', (value,))  # works

A ``DATETIME`` column does not store a time zone, so only your application knows which
one its values are in. Convert the value to that zone and remove the time zone. For a
column that holds UTC times::

    from datetime import timezone

    utc_value = value.astimezone(timezone.utc).replace(tzinfo=None)
    cursor.execute('SELECT * FROM orders WHERE created < %s', (utc_value,))

.. warning::

    ``CAST(%s AS DATETIMEOFFSET)`` avoids the error, but changes the comparison. SQL
    Server treats a value of a type without an offset as UTC when it compares it with a
    ``DATETIMEOFFSET``. If the column holds local times, the query finds the wrong rows
    without any error.

``callproc()`` does not send dates as text. A ``date`` is sent as ``DATE``, and a
``datetime`` as ``DATETIME2`` or, if it has a time zone, as ``DATETIMEOFFSET``, always
with microseconds. ``SET DATEFORMAT`` has no effect on them. SQL Server converts them to
the type of the parameter:

- ``DATETIME`` and ``SMALLDATETIME`` parameters get the rounded value.
- Types without a time zone get the local date and time of the value.
- ``TEXT``, ``NTEXT`` and ``XML`` parameters fail with error 206. Pass a string to them.

``pymssql.output(datetime, value)`` returns a value of the type that was sent:

- If *value* has a time zone, the result has one too. Its UTC offset is zero if the type
  of the parameter has no time zone.
- ``DATETIME`` stores multiples of 1/300 second. The result of such a parameter has the
  microseconds of that fraction, for example ``.996666`` where a query returns
  ``.997000``. Allow for a difference of less than a millisecond when you compare them.

Before TDS 7.3 ``callproc()`` sends text such as ``'2024-03-29T01:02:03.123145-05:00'``. A
``DATETIME`` or ``SMALLDATETIME`` parameter then fails with error 8114 if the value has a
UTC offset other than zero or is not in whole milliseconds.

Error details
=============

.. versionadded:: 2.4.9

:exc:`pymssql.DatabaseError` and its subclasses have the details of the error as
attributes. ``messages`` has the errors the server reported before the rest of the
operation was cancelled, not only the one that was raised::

    try:
        cursor.execute("RAISERROR('one', 16, 1); RAISERROR('two', 16, 1)")
    except pymssql.DatabaseError as error:
        print(error.number, error.severity, error.procedure, error.line)
        for message in error.messages:
            print(message.number, message.text)

Calling stored procedures
=========================

As of pymssql 2.0.0 stored procedures can be called using the rpc interface of
db-lib.

::

    with pymssql.connect(server, user, password, "tempdb") as conn:
        with conn.cursor(as_dict=True) as cursor:
            cursor.execute("""
            CREATE PROCEDURE FindPerson
                @name VARCHAR(100)
            AS BEGIN
                SELECT * FROM persons WHERE name = @name
            END
            """)
            cursor.callproc('FindPerson', ('Jane Doe',))
            for row in cursor:
                print("ID=%d, Name=%s" % (row['id'], row['name']))
            # commit() discards rows that have not been read yet, so call it after the loop;
            # you must call commit() to persist your data if you don't set autocommit to True
            conn.commit()

The server sends output parameters and the return status after all result sets. Read
them when ``nextset()`` has returned ``None``::

    cursor.callproc('my_proc', (5, pymssql.output(int)))
    rows = cursor.fetchall()
    while cursor.nextset():
        pass
    print(cursor.proc_params, cursor.returnvalue)

Do not run another query, commit or roll back on the connection before that.

.. note::

    ``pymssql.output(str)`` returns at most 4000 characters and ``pymssql.output(bytes)``
    at most 8000 bytes, unless the input value is longer than that; longer results are cut
    without an error. Return longer values, for example of ``nvarchar(max)`` parameters,
    as a result set.

    With TDS 7.1, if the input value is longer than 4000 characters, characters of the
    result that are not in the code page of the database are replaced with ``?``.

.. note::

    ``callproc()`` sends an empty string (``''``) or empty binary value (``b''``) as
    NULL. This is a limitation of the FreeTDS function it uses. To send an empty string,
    call the procedure with ``execute()``::

        cursor.execute('EXEC FindPerson %s', ('',))

    For an empty binary value, pass ``bytearray()`` to ``execute()`` instead of ``b''``.

.. note::

    ``callproc()`` does not know the types of the parameters, so it sends ``None`` as
    text. ``BINARY``, ``VARBINARY``, ``TIMESTAMP`` and ``IMAGE`` parameters do not accept
    that and fail with error 257 or 206. Call the procedure with ``execute()`` then::

        cursor.execute('EXEC StorePicture %s, %s', (5, None))

.. note::

    ``callproc()`` sends a ``uuid.UUID`` as ``UNIQUEIDENTIFIER``. SQL Server converts it
    to upper case for a text parameter, while ``execute()`` sends lower case text.

    A ``datetime.time`` is sent as ``TIME`` and must not have a time zone. Before TDS 7.3
    it is sent as text, and ``pymssql.output(datetime.time)`` returns text.

    ``TEXT``, ``NTEXT`` and ``XML`` parameters fail with error 206 for a ``uuid.UUID``
    and, from TDS 7.3 on, for a ``datetime.time``. Pass a string to them.

Using pymssql with cooperative multi-tasking systems
====================================================

.. versionadded:: 2.1.0

You can use the :func:`pymssql.set_wait_callback` function to install a callback
function you should write yourself.

This callback can yield to another greenlet, coroutine, etc. For example, for
gevent_, you could use its :func:`gevent:gevent.socket.wait_read` function::

    import gevent.socket
    import pymssql

    def wait_callback(read_fileno):
        gevent.socket.wait_read(read_fileno)

    pymssql.set_wait_callback(wait_callback)

The above is useful if you're say, running a Gunicorn_ server with the gevent
worker. With this callback in place, when you send a query to SQL server and are
waiting for a response, you can yield to other greenlets and process other
requests. This is super useful when you have high concurrency and/or slow
database queries and lets you use less Gunicorn worker processes and still
handle high concurrency.

.. note:: set_wait_callback() is a pymssql extension to the DB-API 2.0.

.. _gevent: http://gevent.org
.. _wait_read: http://gevent.org/gevent.socket.html#gevent.socket.wait_read
.. _Gunicorn: http://gunicorn.org

Bulk copy
=========

.. versionadded:: 2.2.0

The fastest way to insert data to a SQL Server table is often to use the bulk copy functions, for example::

    conn = pymssql.connect(server, user, password, "tempdb")
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE example (
            col1 INT NOT NULL,
            col2 INT NOT NULL
        )
    """)
    cursor.close()

    conn.bulk_copy("example", [(1, 2)] * 1000000)
    conn.commit()

.. note:: ``bulk_copy`` verifies the column data type only for ``datetime.date``,
   ``datetime.datetime`` and ``datetime.time`` values. It raises ``TypeError`` if they do not match.

If an error interrupts the rows, for example a value that cannot be converted, ``bulk_copy``
closes the connection, because the server still waits for more rows. This rolls back the work
that was not committed, so ``rollback()`` is not needed; it would raise ``InterfaceError``.
Open a new connection to continue.

For more detail on fast data loading in SQL Server, including on bulk copy, read
`The data loading performance guide`_ from Microsoft.

.. _The data loading performance guide: https://docs.microsoft.com/en-us/previous-versions/sql/sql-server-2008/dd425070(v=sql.100)?redirectedfrom=MSDN
