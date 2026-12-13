# -*- coding: utf-8 -*-
"""
Some async tests with gevent.
"""

import datetime
import logging
import unittest

import pytest

import pymssql
from .helpers import mssqlconn, pymssqlconn

log = logging.getLogger(__name__)

# Each greenlet runs a query that waits WAITFOR_SECONDS on the server; the
# greenlets are spawned SPAWN_INTERVAL apart. Run concurrently they finish in
# about WAITFOR_SECONDS + 4 * SPAWN_INTERVAL, run one after another in
# 5 * WAITFOR_SECONDS, so the tests require less than 3 * WAITFOR_SECONDS.
WAITFOR_SECONDS = 2
SPAWN_INTERVAL = 0.2
WAITFOR_DELAY = "WAITFOR DELAY '00:00:%02d'" % WAITFOR_SECONDS

gevent = pytest.importorskip("gevent")
try:
    import gevent.socket
except ImportError:
    pytest.skip('gevent is not available', allow_module_level=True)


@pytest.mark.mssql_server_required
class GreenletTests(unittest.TestCase):

    def tearDown(self):
        # The wait callback is process-wide. Left set, test_timeout's callback
        # makes every later query that waits more than 1 second fail.
        pymssql.set_wait_callback(None)

    def greenlet_run_pymssql_execute(self, num):
        with pymssqlconn() as conn:
            cur = conn.cursor()
            cur.execute("""
            %s
            SELECT CURRENT_TIMESTAMP
            """ % WAITFOR_DELAY)
            row = cur.fetchone()
            print("greenlet_run_pymssql_execute: num = %r; row = %r" % (num, row))

    def greenlet_run_pymssql_callproc(self, num):
        with pymssqlconn() as conn:
            cur = conn.cursor()
            proc_name = 'my_proc'
            # print("~~ Checking for stored proc (num=%r)..." % num)
            # cur.execute("IF OBJECT_ID('%s', 'P') IS NOT NULL DROP PROCEDURE %s" % (proc_name, proc_name))
            # print("~~ Creating stored proc (num=%r)..." % num)
            # cur.execute("""
            # CREATE PROCEDURE %s AS
            # BEGIN
            #     SET NOCOUNT ON
            #     WAITFOR DELAY '00:00:05'  -- sleep for 5 seconds
            #     SELECT CURRENT_TIMESTAMP
            # END
            # """ % (proc_name,))
            # print("~~ Calling stored proc (num=%r)..." % num)
            cur.callproc(proc_name, ())
            # print("~~ callproc returned (num=%r)..." % num)
            cur.nextset()
            row = cur.fetchone()
            print("greenlet_run_pymssql_callproc: num = %r; row = %r" % (num, row))
            cur.close()

    def greenlet_run_mssql_execute(self, num):
        conn = mssqlconn()
        conn.execute_query("""
        %s
        SELECT CURRENT_TIMESTAMP
        """ % WAITFOR_DELAY)
        for row in conn:
            print("greenlet_run_mssql_execute: num = %r; row = %r" % (num, row))
            pass
        conn.close()

    def _run_all_greenlets(self, greenlet_task):
        greenlets = []

        dt1 = datetime.datetime.now()

        for i in range(5):
            gevent.sleep(SPAWN_INTERVAL)
            greenlets.append(gevent.spawn(greenlet_task, i))

        gevent.joinall(greenlets)

        dt2 = datetime.datetime.now()

        return dt2 - dt1

    @pytest.mark.slow
    def test_gevent_socket_pymssql_execute_wait_read_concurrency(self):
        def wait_callback(read_fileno):
            gevent.socket.wait_read(read_fileno)

        pymssql.set_wait_callback(wait_callback)

        elapsed_time = self._run_all_greenlets(
            self.greenlet_run_pymssql_execute)

        log.debug("concurrent greenlets took %s", elapsed_time)
        self.assertTrue(
            elapsed_time < datetime.timedelta(seconds=3 * WAITFOR_SECONDS),
            'elapsed_time < 3 * WAITFOR_SECONDS')

    @pytest.mark.slow
    def test_gevent_socket_pymssql_callproc_wait_read_concurrency(self):
        def wait_callback(read_fileno):
            gevent.socket.wait_read(read_fileno)

        pymssql.set_wait_callback(wait_callback)

        with pymssqlconn() as conn:
            cur = conn.cursor()
            proc_name = 'my_proc'
            cur.execute("IF OBJECT_ID('%s', 'P') IS NOT NULL DROP PROCEDURE %s" % (proc_name, proc_name))
            cur.execute("""
            CREATE PROCEDURE %s AS
            BEGIN
                SET NOCOUNT ON
                %s
                SELECT CURRENT_TIMESTAMP
            END
            """ % (proc_name, WAITFOR_DELAY))
            conn.commit()

        elapsed_time = self._run_all_greenlets(
            self.greenlet_run_pymssql_callproc)

        log.debug("concurrent greenlets took %s", elapsed_time)
        self.assertTrue(
            elapsed_time < datetime.timedelta(seconds=3 * WAITFOR_SECONDS),
            'elapsed_time < 3 * WAITFOR_SECONDS')

    @pytest.mark.slow
    def test_gevent_socket_mssql_execute_wait_read_concurrency(self):
        def wait_callback(read_fileno):
            gevent.socket.wait_read(read_fileno)

        pymssql.set_wait_callback(wait_callback)

        elapsed_time = self._run_all_greenlets(
            self.greenlet_run_mssql_execute)

        log.debug("concurrent greenlets took %s", elapsed_time)
        self.assertTrue(
            elapsed_time < datetime.timedelta(seconds=3 * WAITFOR_SECONDS),
            'elapsed_time < 3 * WAITFOR_SECONDS')

    def test_timeout(self):

        def wait_callback(read_fileno):
            gevent.socket.wait_read(read_fileno, timeout=1)

        pymssql.set_wait_callback(wait_callback)

        with self.assertRaises(Exception) as cm:
            self.greenlet_run_mssql_execute(1)

        exc = cm.exception
        self.assertTrue(isinstance(exc, gevent.socket.timeout))
