# -*- coding: utf-8 -*-
"""
Various test helper functions.
"""

import logging
import os
import socket
import struct
import sysconfig
import threading
import uuid

import pytest
from pymssql import _mssql
import pymssql


def eq_(a, b):
    assert a == b, f"'{a}' != '{b}'"

def skip_test(reason='No reason given to skip_test'):
    pytest.skip(reason)

def mark_slow(f):
    return f

mssql_server_required = pytest.mark.mssql_server_required

# Checks the build, not sys._is_gil_enabled(): importing an extension module can turn
# the GIL on, and the tests would then be skipped instead of failing.
free_threaded_build_required = pytest.mark.skipif(
    not sysconfig.get_config_var('Py_GIL_DISABLED'),
    reason="Requires free-threaded Python")


def closed_local_port():
    """Return a local TCP port with nothing listening on it.

    A connect to it is refused at once, so tests of failed connects do not wait
    for a network timeout.
    """
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    log.debug("closed local port %d", port)
    return port


def rss_kib():
    """Return the resident set size of this process in KiB.

    Leak tests use it for C memory, which tracemalloc does not see. It uses
    psutil when installed (CI installs it only where a binary wheel exists),
    else /proc on Linux, and skips the test when neither is available.
    """
    try:
        import psutil
    except ImportError:
        pass
    else:
        return psutil.Process().memory_info().rss // 1024
    try:
        with open("/proc/self/statm") as statm:
            pages = int(statm.read().split()[1])
    except OSError:
        pytest.skip("needs psutil or /proc/self/statm")
    return pages * os.sysconf("SC_PAGE_SIZE") // 1024


class DroppingServer:
    """Local listener that accepts, reads the prelogin packet and hangs up.

    A connect to it fails quickly on every platform. A closed port is slower on
    Windows, which retries a refused connect (about 2 s per connect, inferred
    from CI timings).
    """

    def __init__(self):
        self._socket = socket.socket()
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._socket.bind(("127.0.0.1", 0))
        self._socket.listen(64)
        # close() does not wake a thread blocked in accept(), so the loop polls
        # an event with a short accept timeout.
        self._socket.settimeout(0.2)
        self.port = self._socket.getsockname()[1]
        self.accepted = 0
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self):
        self._thread.start()
        log.debug("dropping server listening on port %d", self.port)
        return self

    def __exit__(self, *args):
        self._stopping.set()
        self._socket.close()
        self._thread.join(timeout=1)
        log.debug("dropping server on port %d stopped, %d connection(s) accepted",
                  self.port, self.accepted)

    def _serve(self):
        while not self._stopping.is_set():
            try:
                client, _ = self._socket.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            self.accepted += 1
            try:
                client.settimeout(5)
                _read_tds_packet(client)
            except OSError:
                pass
            finally:
                # The whole packet has been read, so closing sends FIN, not RST:
                # the client always sees EOF (20017), never "connection reset".
                try:
                    client.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                client.close()


def _read_exactly(sock, size):
    data = b""
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            break
        data += chunk
    return data


def _read_tds_packet(sock):
    """Read one TDS packet: an 8-byte header whose bytes 2-3 hold the length."""
    header = _read_exactly(sock, 8)
    if len(header) < 8:
        return header
    length = int.from_bytes(header[2:4], "big")
    return header + _read_exactly(sock, max(length - 8, 0))


def _tds_packet(body):
    return struct.pack(">BBHHBB", 0x04, 0x01, len(body) + 8, 0, 1, 0) + body


def _prelogin_response():
    options = [(0x00, b"\x0f\x00\x0b\xb8\x00\x00"), (0x01, b"\x02")]
    header, data = b"", b""
    offset = 5 * len(options) + 1
    for token, payload in options:
        header += struct.pack(">BHH", token, offset, len(payload))
        offset += len(payload)
        data += payload
    return _tds_packet(header + b"\xff" + data)


def _login_response(tds_version):
    name = "tds-stub".encode("utf-16-le")
    login_ack = (
        b"\x01" + tds_version[::-1] + bytes([len(name) // 2]) + name
        + b"\x10\x00\x00\x00"
    )
    env = "4096".encode("utf-16-le")
    env_change = (
        b"\x04" + bytes([len(env) // 2]) + env
        + bytes([len(env) // 2]) + env
    )
    done = b"\xfd" + struct.pack("<HHQ", 0, 0, 0)
    return _tds_packet(
        b"\xad" + struct.pack("<H", len(login_ack)) + login_ack
        + b"\xe3" + struct.pack("<H", len(env_change)) + env_change + done
    )


def _read_exact(sock, size):
    """Like _read_exactly(), but raise ConnectionError at EOF."""
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise ConnectionError("client disconnected")
        data.extend(chunk)
    return bytes(data)


class _TdsStub:
    """Local server that accepts every login and answers only the first batch.

    That is enough to connect. Later batches get no answer, so they time out. The
    body of the last LOGIN7 packet is in the attribute login.
    """

    def __init__(self):
        self._socket = socket.socket()
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._socket.bind(("127.0.0.1", 0))
        self._socket.listen()
        self._socket.settimeout(0.2)
        self.port = self._socket.getsockname()[1]
        self._stopping = threading.Event()
        self._clients = []
        self._clients_lock = threading.Lock()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *args):
        self._stopping.set()
        self._socket.close()
        self._thread.join(timeout=1)
        with self._clients_lock:
            for client in self._clients:
                # close() alone does not end a connection that another thread
                # is reading from; shutdown() makes the peer see EOF.
                try:
                    client.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                client.close()

    def _serve(self):
        while not self._stopping.is_set():
            try:
                client, _ = self._socket.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            with self._clients_lock:
                self._clients.append(client)
            threading.Thread(
                target=self._serve_client, args=(client,), daemon=True
            ).start()

    def _serve_client(self, client):
        client.settimeout(15)
        batches = 0
        try:
            while True:
                header = _read_exact(client, 8)
                packet_type = header[0]
                length = struct.unpack(">H", header[2:4])[0]
                body = _read_exact(client, length - 8)
                if packet_type == 0x12:
                    client.sendall(_prelogin_response())
                elif packet_type == 0x10:
                    self.login = body
                    client.sendall(_login_response(body[4:8]))
                elif packet_type == 0x01:
                    batches += 1
                    if batches == 1:
                        done = b"\xfd" + struct.pack("<HHQ", 0x0010, 0, 0)
                        client.sendall(_tds_packet(done))
                    # Leave the query batch unanswered to trigger its timeout.
        except (ConnectionError, OSError, TimeoutError):
            return



class Config(object):
    def __str__(self):
        return f"server={self.server}, port={self.port}, database={self.database}, " \
               f"user={self.user}, password={self.password}"

config = Config()

global_mssqlconn = None

def server_side_params_by_default():
    """Whether the helpers turn server_side_params on, to run the suite in that mode.

    Set PYMSSQL_TEST_SERVER_SIDE_PARAMS=1 for that. Tests that call connect() directly do
    not use the mode. They test something before the first query with a parameter:

    * connecting and its options: test_config, test_connection_as_dict, test_connections,
      test_database, test_issue_325, test_login_record, test_pymssql
      (TestBasicConnection), test_strict_encryption;
    * failed logins and their messages: test_charset, test_connection_timeout,
      test_err_handle, test_issue_45, test_issue_512, test_issue_852, test_login_errors,
      test_memory;
    * the default of the option itself: test_server_side_params.

    test_sqlalchemy has an engine for each mode. Tests that pass
    server_side_params=False say why.
    """
    return os.environ.get('PYMSSQL_TEST_SERVER_SIDE_PARAMS') == '1'


def mssqlconn(conn_properties=None, server_side_params=None):
    if server_side_params is None:
        server_side_params = server_side_params_by_default()
    return _mssql.connect(
        server=config.server,
        user=config.user,
        password=config.password,
        database=config.database,
        port=config.port,
        conn_properties=conn_properties,
        server_side_params=server_side_params
    )


def pymssqlconn(**kwargs):
    kwargs.setdefault('server_side_params', server_side_params_by_default())
    return pymssql.connect(
        server=config.server,
        user=config.user,
        password=config.password,
        database=config.database,
        port=config.port,
        **kwargs
    )


log = logging.getLogger(__name__)

SESSION_DATABASE_PREFIX = 'pymssql_test_'


def _server_description():
    # Never log `config` itself: Config.__str__ includes the password.
    return f"server={config.server}, port={config.port}, database={config.database}"


def connect_test_server():
    """Open the connection used to manage the session database.

    Sets ``global_mssqlconn``; ``pytest_collection_modifyitems`` skips server tests
    when it stays None. Returns True if the server is reachable.
    """
    global global_mssqlconn

    log.debug("Connecting to the test server: %s", _server_description())
    try:
        global_mssqlconn = mssqlconn()
    except Exception as exc:
        log.warning("Could not connect to the test server (%s): %s",
                    _server_description(), exc)
        return False
    log.info("Connected to the test server: %s, server_side_params=%s",
             _server_description(), server_side_params_by_default())
    return True


def close_test_server():
    """Close the connection opened by connect_test_server(), if any."""
    global global_mssqlconn

    if global_mssqlconn is None:
        return
    try:
        global_mssqlconn.close()
        log.debug("Closed the test server connection")
    except Exception as exc:
        log.warning("Could not close the test server connection: %s", exc)
    global_mssqlconn = None


def session_database_name():
    """Return a new, unique name for this process's test database."""
    worker = os.environ.get('PYTEST_XDIST_WORKER', 'main')
    return f"{SESSION_DATABASE_PREFIX}{worker}_{uuid.uuid4().hex[:8]}"


def _execute(sql):
    log.debug("SQL: %s", sql)
    global_mssqlconn.execute_non_query(sql)


def create_session_database(name):
    """Create database ``name``. Returns False if the login may not do that."""
    try:
        _execute(f"CREATE DATABASE [{name}]")
    except _mssql.MSSQLDatabaseException as exc:
        log.warning("Could not create test database %s: %s", name, exc)
        return False
    log.info("Created test database %s", name)
    return True


def _drop_database(name):
    # A wait callback left by a test (it is process-wide) could time out the
    # ALTER DATABASE below while it waits for other sessions to roll back.
    if _mssql.wait_callback is not None:
        log.debug("Clearing wait callback %r before dropping %s",
                  _mssql.wait_callback, name)
        _mssql.set_wait_callback(None)
    _execute("USE master")
    _execute(f"ALTER DATABASE [{name}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE")
    _execute(f"DROP DATABASE [{name}]")


def drop_session_database(name):
    """Drop database ``name``, closing connections that still use it.

    Errors are logged, not raised: a database left behind is removed later by
    sweep_orphan_session_databases().
    """
    try:
        _drop_database(name)
    except Exception as exc:
        log.warning("Could not drop test database %s: %s", name, exc)
        return False
    log.info("Dropped test database %s", name)
    return True


def sweep_orphan_session_databases(max_age_hours=24):
    """Drop test databases left by runs that ended without cleaning up.

    Only databases older than ``max_age_hours`` are dropped, so databases of runs
    still in progress are kept.
    """
    try:
        sql = ("SELECT name FROM sys.databases"
               " WHERE name LIKE 'pymssql[_]test[_]%'"
               f" AND create_date < DATEADD(hour, -{int(max_age_hours)}, GETDATE())")
        log.debug("SQL: %s", sql)
        global_mssqlconn.execute_query(sql)
        names = [row['name'] for row in global_mssqlconn]
    except Exception as exc:
        log.warning("Could not list old test databases: %s", exc)
        return
    log.debug("Old test databases found: %s", names)
    for name in names:
        log.info("Dropping old test database %s", name)
        drop_session_database(name)


def drop_table(conn, tname):
    sql = "if object_id('%s') is not null drop table %s" % (tname, tname)
    conn.execute_non_query(sql)


def clear_table(conn, tname):
    sql = 'delete from %s' % tname
    conn.execute_non_query(sql)


class PyTableBase(object):
    tname = 'pymssql'
    cols = tuple()
    idtype = None

    @classmethod
    def table_sql(cls):
        return 'CREATE TABLE %s (%s)' % (cls.tname, ', '.join(cls.cols))

    @classmethod
    def newconn(cls):
        cls.conn = pymssqlconn()

    @classmethod
    def setup_class(cls):
        cls.newconn()
        # table related commands managed by this class are handled in a
        # different connection
        cls._conn = mssqlconn()
        drop_table(cls._conn, cls.tname)
        cls._conn.execute_non_query(cls.table_sql())

    def setUp(self):
        clear_table(self._conn, self.tname)

    def row_count(self):
        sql = 'select count(*) from %s' % self.tname
        return self.conn._conn.execute_scalar(sql)

    def execute(self, sql, params=None):
        cur = self.conn.cursor()
        cur.execute(sql, params)
        return cur


class TableManager(object):
    def __init__(self, conn, tname, *cols):
        self.conn = conn
        self.tname = tname
        self.cols = cols

        self.create()

    def table_sql(self):
        return 'CREATE TABLE %s (%s)' % (self.tname, ', '.join(self.cols))

    def drop(self):
        #mssql
        sql = "if object_id('%s') is not null drop table %s" % (
            self.tname, self.tname)
        try:
            self.execute(sql)
        except Exception as e:
            self.conn.rollback()
            if 'syntax error' not in str(e):
                raise
            #sqlite
            sql = 'drop table if exists %s' % self.tname
            self.execute(sql)

    def execute(self, sql):
        cur = self.conn.cursor()
        cur.execute(sql)
        self.conn.commit()

    def create(self):
        self.drop()
        self.execute(self.table_sql())

    def clear(self):
        sql = 'delete from %s' % self.tname
        self.execute(sql)

    def count(self):
        sql = 'select count(*) from %s' % self.tname
        cur = self.conn.cursor()
        cur.execute(sql)
        return cur.fetchone()[0]


class DBAPIBase(object):

    def execute(self, sql):
        cur = self.conn.cursor()
        cur.execute(sql)
        return cur

    def executemany(self, sql, params_seq, batch_size=1):
        cur = self.conn.cursor()
        cur.executemany(sql, params_seq, batch_size=batch_size)
        return cur


class CursorBase(DBAPIBase):
    """
    This is a "base" object because I have an uncommitted test module
    that runs these tests against psycopg to see what its behavior is.
    When psycopg comparison isn't needed anymore, this class can be moved to
    test_pymssql and used directly.
    """
    @classmethod
    def setup_class(cls):
        cls.newconn()
        cls.t1 = TableManager(cls.conn, 'test', 'id int', 'name varchar(50)')

    def setup_method(self, method):
        self.conn.rollback()
        self.t1.clear()
        self.execute("insert into test values (1, 'one')")
        self.execute("insert into test values (2, 'two')")
        self.execute("insert into test values (3, 'three')")
        self.execute("insert into test values (4, 'four')")
        self.execute("insert into test values (5, 'five')")
        self.conn.commit()

    def test_description_not_used(self):
        cur = self.conn.cursor()
        assert cur.description is None

    def test_description_after_insert(self):
        cur = self.execute("insert into test values (6, 'six')")
        self.conn.commit()
        assert cur.description is None

    def test_description_after_select(self):
        cur = self.execute('select * from test')
        eq_(len(cur.description), 2)
        eq_(cur.description[0][0], 'id')
        eq_(self.dbmod.NUMBER, cur.description[0][1])
        eq_(cur.description[1][0], 'name')
        eq_(self.dbmod.STRING, cur.description[1][1])

    def test_sticky_description(self):
        cur = self.execute('select * from test')
        eq_(len(cur.description), 2)

        cur2 = self.execute('select id from test')
        eq_(len(cur2.description), 1)

        # description of first cursor should not be affected
        eq_(len(cur.description), 2)

    def test_fetchone(self):
        cur = self.execute('select * from test order by id')
        res = cur.fetchone()
        eq_(res[0], 1)
        res = cur.fetchone()
        eq_(res[0], 2)

        for x in range(0, 5):
            if cur.fetchone() is None:
                # make sure another call is also None and no exception is
                # raised
                assert cur.fetchone() is None
                break
            if x == 5:
                assert False, 'expected cur.fetchone() to be None'

    def test_insert_rowcount(self):
        cur = self.execute("insert into test values (6, 'six')")
        eq_(cur.rowcount, 1)
        self.conn.rollback()

    def test_delete_rowcount(self):
        cur = self.execute("delete from test where id = 5")
        eq_(cur.rowcount, 1)
        cur = self.execute("delete from test where id > 1")
        eq_(cur.rowcount, 3)
        self.conn.rollback()

    def test_update_rowcount(self):
        cur = self.execute("update test set name = 'foo' where id > 1")
        eq_(cur.rowcount, 4)
        self.conn.rollback()

    def test_select_rowcount(self):
        cur = self.execute('select * from test')
        eq_(cur.rowcount, -1)
        cur.fetchall()
        eq_(cur.rowcount, 5)

    def test_fetchone_rowcount(self):
        cur = self.execute('select * from test')
        eq_(cur.rowcount, -1)

        for _ in iter(cur.fetchone, None):
            eq_(cur.rowcount, -1)

        eq_(cur.rowcount, 5)

    def test_fetchmany_rowcount(self):
        cur = self.execute('select * from test')
        eq_(cur.rowcount, -1)

        for _ in iter(cur.fetchmany, []):
            eq_(cur.rowcount, -1)

        eq_(cur.rowcount, 5)

    def test_as_dict(self):
        # test for http://code.google.com/p/pymssql/issues/detail?id=92
        cur = self.conn.cursor(as_dict=True)
        cur.execute("SELECT 'foo' AS first_name, 'bar' AS last_name")
        eq_(cur.fetchall(), [{'first_name': 'foo', 'last_name': 'bar'}])

    def test_as_dict_no_column_name(self):
        cur = self.conn.cursor(as_dict=True)
        try:
            # SQL Server >= 2008:
            #
            #   SELECT MAX(x), MIN(x) AS [MIN(x)]
            #   FROM (VALUES (1), (2), (3))
            #   AS foo(x)
            #
            # SQL Server = 2005 (remove when we drop support for it):
            #
            #   SELECT MAX(x), MIN(x) AS [MIN(x)]
            #   FROM (SELECT 1
            #         UNION ALL
            #         SELECT 2
            #         UNION ALL
            #         SELECT 3)
            #   AS foo(x)
            cur.execute(
                "SELECT MAX(x), MIN(x) AS [MIN(x)] "
                "FROM (SELECT 1"
                "      UNION ALL"
                "      SELECT 2"
                "      UNION ALL"
                "      SELECT 3) AS foo(x)")
            assert False, "Didn't raise InterfaceError"
        except pymssql.ColumnsWithoutNamesError as exc:
            eq_(exc.columns_without_names, [0])

    def test_as_dict_no_column_name_2(self):
        cur = self.conn.cursor(as_dict=True)
        try:
            # SQL Server >= 2008:
            #
            #   SELECT MAX(x), MAX(y) AS [MAX(y)], MIN(y)
            #   FROM (VALUES (1, 2), (2, 3), (3, 4))
            #   AS foo(x, y)
            #
            # SQL Server = 2005 (remove when we drop support for it):
            #
            #   SELECT MAX(x), MAX(y) AS [MAX(y)], MIN(y)
            #   FROM (SELECT (1, 2)
            #         UNION ALL
            #         SELECT (2, 3)
            #         UNION ALL
            #         SELECT (3, 4))
            #   AS foo(x, y)
            cur.execute(
                "SELECT MAX(x), MAX(y) AS [MAX(y)], MIN(y) "
                "FROM (SELECT 1, 2"
                "      UNION ALL"
                "      SELECT 2, 3"
                "      UNION ALL"
                "      SELECT 3, 4) AS foo(x, y)")
            assert False, "Didn't raise InterfaceError"
        except pymssql.ColumnsWithoutNamesError as exc:
            eq_(exc.columns_without_names, [0, 2])

    def test_fetchmany(self):
        cur = self.conn.cursor()
        cur.execute('select * from test')
        eq_(len(cur.fetchmany(2)), 2)
        eq_(len(cur.fetchmany(2)), 2)
        eq_(len(cur.fetchmany(2)), 1)

        # now a couple extra for good measure
        eq_(len(cur.fetchmany(2)), 0)
        eq_(len(cur.fetchmany(2)), 0)

    def test_execute_many(self):
        cur = self.executemany(
            "delete from test where id = %(id)s",
            [{'id': 1}, {'id': 2}])
        self.conn.commit()
        eq_(self.t1.count(), 3)
        eq_(cur.rowcount, 2)

    def test_executemany_many(self):
        self.executemany(
            "delete from test where id = %(id)s",
            [{'id': 1}, {'id': 2}],
            batch_size=100)
        self.conn.commit()
        eq_(self.t1.count(), 3)

    def test_executemany_insert(self):
        cur = self.conn.cursor()
        cur.execute('delete from test')
        N = 1000
        self.executemany(
            "insert into test (id, name) values (%s, %s)",
            ((i, f"i={i * 10}") for i in range(N)))
        self.conn.commit()
        eq_(self.t1.count(), N)
        cur.execute("select id, name from test order by id")
        eq_(cur.fetchall(), [(i, f"i={i * 10}") for i in range(N)])


def clear_db():
    conn = mssqlconn()
    mapping = {
        'P': 'drop procedure [%(name)s]',
        'C': 'alter table [%(parent_name)s] drop constraint [%(name)s]',
        ('FN', 'IF', 'TF'): 'drop function [%(name)s]',
        'V': 'drop view [%(name)s]',
        'F': 'alter table [%(parent_name)s] drop constraint [%(name)s]',
        'U': 'drop table [%(name)s]',
    }
    delete_sql = []
    for type, drop_sql in mapping.items():
        sql = 'select name, object_name( parent_object_id ) as parent_name '\
            'from sys.objects where type in (\'%s\')' % '", "'.join(type)
        conn.execute_query(sql)
        for row in conn:
            if row['name'][0] not in ('#','@'):
                delete_sql.append(drop_sql % dict(row))
    for sql in delete_sql:
        conn.execute_non_query(sql)


class StoredProc(object):
    def __init__(self, name, args, body, mssql=None):
        self.name = name
        self.args = args
        self.body = body
        self.mssql = mssql
        logger_name = '.'.join([__name__, self.__class__.__name__, self.name])
        self.logger = logging.getLogger(logger_name)

    def create(self, mssql=None):
        mssql = mssql or self.mssql
        if not mssql:
            mssql = self.mssql = mssqlconn()

        try:
            self.drop(mssql)
        except:
            pass

        mssql.execute_non_query("""
        CREATE PROCEDURE [dbo].[%(name)s]
            %(args)s
        AS
        BEGIN
            %(body)s
        END
        """ % {
            'name': self.name,
            'args': '\n'.join(self.args),
            'body': self.body,
        })
        self.logger.debug("Created stored proc: %r" % self.name)
        return self

    def execute(self, mssql=None, args=()):
        mssql = mssql or self.mssql
        if not mssql:
            mssql = self.mssql = mssqlconn()
        proc = mssql.init_procedure(self.name)
        for arg in args:
            proc.bind(*arg)
        self.logger.debug("Calling stored proc: %r" % self.name)
        proc.execute()
        self.logger.debug("Called stored proc: %r" % self.name)

    def drop(self, mssql=None):
        mssql = mssql or self.mssql
        if not mssql:
            mssql = self.mssql = mssqlconn()
        mssql.execute_non_query("DROP PROCEDURE [dbo].[%s]" % self.name)
        self.logger.debug("Dropped stored proc: %r" % self.name)
        if self.mssql:
            self.mssql.close()
            self.logger.debug("Closed mssql connection: %r" % self.mssql)
            self.mssql = None

    def __enter__(self):
        return self

    def __exit__(self, type, value, tb):
        self.drop()


def get_sql_server_version(mssql_connection):
    """
    Returns the version of the SQL Server in use:
    """
    result = mssql_connection.execute_scalar(
        "SELECT CAST(SERVERPROPERTY('ProductVersion') as varchar)"
    )
    ver_code = int(result.split('.')[0])
    if ver_code >= 12:
        major_version = 2014
    elif ver_code == 11:
        major_version = 2012
    elif ver_code == 10:
        major_version = 2008
    elif ver_code == 9:
        major_version = 2005
    else:
        major_version = 2000
    return major_version



@mssql_server_required
class TestCaseWithTable:

    table_name = "dbo.test1"
    ddl_create = f"CREATE TABLE {table_name} (test DATETIME2)"

    @classmethod
    def setup_class(cls):
        cls.conn = mssqlconn()
        cls.create_table()

    @classmethod
    def create_table(cls):
        cls.ddl_drop = f"IF OBJECT_ID('{cls.table_name}') IS NOT NULL DROP TABLE {cls.table_name}"
        cls.conn.execute_non_query(cls.ddl_drop)
        cls.conn.execute_non_query(cls.ddl_create)

    @classmethod
    def teardown_class(cls):
        cls.conn.execute_non_query(cls.ddl_drop)

    def setup_method(self, method):
        self.conn.execute_non_query(f"DELETE FROM {self.table_name}")

    def insert_and_select(self, cname, value, params_as_dict=False):
        if params_as_dict:
            inssql = f'insert into {self.table_name} ({cname}) values (%(value)s)'
            self.conn.execute_non_query(inssql, dict(value=value))
        else:
            inssql = f'insert into {self.table_name} ({cname}) values (%s)'
            self.conn.execute_non_query(inssql, value)
        self.conn.execute_query(f'select {cname} from {self.table_name}')
        rows = tuple(self.conn)
        eq_(len(rows), 1)
        cval = rows[0][cname]
        return cval
