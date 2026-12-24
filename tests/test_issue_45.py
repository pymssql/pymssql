"""DB-API exceptions carry all error information of the server.

Issue: https://github.com/pymssql/pymssql/issues/45
"""

import pickle
import signal
import sys

import pymssql
import pytest
from pymssql import _mssql

from .helpers import config, mssqlconn, pymssqlconn

pytestmark = pytest.mark.mssql_server_required


@pytest.fixture
def conn():
    connection = pymssqlconn(autocommit=True)
    yield connection
    connection.close()


def test_exception_attributes(conn):
    cursor = conn.cursor()
    cursor.execute("CREATE PROCEDURE #fail AS\nBEGIN\n"
                   "    RAISERROR(N'one', 16, 3)\nEND")
    with pytest.raises(pymssql.OperationalError) as excinfo:
        cursor.execute("EXEC #fail")

    error = excinfo.value
    assert (error.number, error.severity, error.state, error.line) == (50000, 16, 3, 3)
    assert error.procedure.startswith("#fail")
    assert error.server
    assert error.args[0] == 50000
    assert isinstance(error.__cause__, _mssql.MSSQLDatabaseException)


def test_all_messages_of_the_batch(conn):
    with pytest.raises(pymssql.OperationalError) as excinfo:
        conn.cursor().execute("RAISERROR('one', 16, 3); RAISERROR('two', 16, 4)")

    messages = excinfo.value.messages
    assert [(m.number, m.severity, m.state, m.text) for m in messages] == [
        (50000, 16, 3, "one"), (50000, 16, 4, "two")]


@pytest.mark.parametrize("sql, cls, number", [
    ("SELECT * FROM pymssql_no_such_table", pymssql.ProgrammingError, 208),
    ("DECLARE @t TABLE (a int NOT NULL); INSERT @t VALUES (NULL)",
     pymssql.IntegrityError, 515),
    ("SELECT 1/0", pymssql.OperationalError, 8134),
])
def test_exception_classes_are_unchanged(conn, sql, cls, number):
    cursor = conn.cursor()
    with pytest.raises(pymssql.DatabaseError) as excinfo:
        cursor.execute(sql)
        cursor.fetchall()

    assert type(excinfo.value) is cls
    assert excinfo.value.number == number


def test_failed_connect_has_attributes():
    # A direct connect: the rejected login is what is tested.
    with pytest.raises(pymssql.OperationalError) as excinfo:
        pymssql.connect(server=config.server, port=config.port,
                        user="pymssql_no_such_login", password="wrong")

    assert excinfo.value.number == 18456
    assert 18456 in [m.number for m in excinfo.value.messages]


def test_attributes_default_to_none():
    error = pymssql.OperationalError("made by the application")

    assert error.number is None
    assert error.messages == ()


def test_messages_do_not_leak_into_the_next_error(conn):
    cursor = conn.cursor()
    for text in ("first", "second"):
        with pytest.raises(pymssql.OperationalError) as excinfo:
            cursor.execute(f"RAISERROR('{text}', 16, 1)")
        assert [m.text for m in excinfo.value.messages] == [text]


def test_message_handler_gets_the_number(conn):
    received = []

    def handler(msgstate, severity, srvname, procname, line, msgtext, msgno):
        received.append((msgno, msgtext))

    conn._conn.set_msghandler(handler)
    conn._conn.execute_non_query("PRINT 'hello'")

    assert (0, b"hello") in received


def test_message_handler_without_number_still_works(conn):
    received = []

    def handler(msgstate, severity, srvname, procname, line, msgtext):
        received.append(msgtext)

    conn._conn.set_msghandler(handler)
    conn._conn.execute_non_query("PRINT 'hello'")

    assert b"hello" in received


def _unusual_first_name(msgno, severity, srvname, procname, line, msgtext):
    pass


def _unusual_varargs(*msgno):
    pass


@pytest.mark.parametrize("handler", [_unusual_first_name, _unusual_varargs])
def test_message_handler_with_unusual_msgno(conn, handler):
    """The handler is called without the number."""
    conn._conn.set_msghandler(handler)
    with pytest.raises(pymssql.ProgrammingError) as excinfo:
        conn.cursor().execute("SELECT * FROM pymssql_no_such_table")

    assert excinfo.value.number == 208


def test_failing_message_handler_does_not_hide_the_error(conn):
    def handler(*args):
        raise ValueError("a bug in the handler")

    conn._conn.set_msghandler(handler)
    with pytest.raises(pymssql.ProgrammingError) as excinfo:
        conn.cursor().execute("SELECT * FROM pymssql_no_such_table")

    assert excinfo.value.number == 208


def test_failed_commit_has_attributes():
    with pymssqlconn() as connection:
        connection.cursor().execute("ROLLBACK")
        with pytest.raises(pymssql.OperationalError, match="Cannot commit") as excinfo:
            connection.commit()

    assert excinfo.value.number == 3902


def test_timeout_does_not_get_the_procedure_of_an_earlier_message():
    with pymssqlconn(timeout=1) as connection:
        cursor = connection.cursor()
        cursor.execute("CREATE PROCEDURE #slow AS\n"
                       "RAISERROR('note', 7, 1) WITH NOWAIT; WAITFOR DELAY '00:00:03'")
        with pytest.raises(pymssql.OperationalError) as excinfo:
            cursor.execute("EXEC #slow")

    error = excinfo.value
    assert [m.text for m in error.messages] == ["note"]
    assert (error.number, error.procedure, error.line) == (20047, "", 0)


def test_message_text_in_other_charset():
    # A direct connect: the connection parameter is what is tested.
    with pymssqlconn(charset="CP1252") as connection:
        with pytest.raises(pymssql.OperationalError) as excinfo:
            connection.cursor().execute("RAISERROR(N'café', 16, 1)")
        assert excinfo.value.messages[0].text == "café"


@pytest.mark.skipif(sys.platform == "win32", reason="Uses SIGALRM")
def test_keyboard_interrupt_is_not_lost(conn):
    def interrupt(signum, frame):
        raise KeyboardInterrupt

    conn.cursor().execute("CREATE PROCEDURE #ok AS SELECT 42")
    previous = signal.signal(signal.SIGALRM, interrupt)
    signal.setitimer(signal.ITIMER_REAL, 0.1)
    try:
        with pytest.raises(KeyboardInterrupt):
            conn.cursor().execute(
                "WAITFOR DELAY '00:00:00.500'; EXEC('SELECT * FROM pymssql_no_such_table')")
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)

    # The error of the interrupted query must not be reported for the next call.
    cursor = conn.cursor()
    cursor.callproc("#ok")
    assert cursor.fetchall() == [(42,)]


@pytest.mark.parametrize("protocol", [0, pickle.HIGHEST_PROTOCOL])
def test_server_error_can_be_pickled(protocol):
    connection = mssqlconn()
    try:
        with pytest.raises(_mssql.MSSQLDatabaseException) as excinfo:
            connection.execute_non_query("SELECT * FROM pymssql_no_such_table")
    finally:
        connection.close()

    error = excinfo.value
    copy = pickle.loads(pickle.dumps(error, protocol))
    assert type(copy) is type(error)
    assert copy.args == error.args
    names = ("number", "severity", "state", "line", "text", "srvname", "procname",
             "messages", "message")
    assert [getattr(copy, name) for name in names] == \
        [getattr(error, name) for name in names]
    assert copy.number == 208
    assert copy.messages
