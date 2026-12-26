"""
Test free-threaded Python support.

These tests specifically verify that pymssql works correctly with
free-threaded Python builds (cp314t and later) where the GIL is removed.
"""

import contextlib
import queue
import sys
import sysconfig
import threading
import time
import unittest

import pytest

from .helpers import free_threaded_build_required, mssqlconn, pymssqlconn


def run_threads(target, num_threads, timeout=60):
    """Run target(thread_id) in num_threads threads and fail if any does not finish.

    The timeout is for all threads together. They are daemon threads, so that a
    hung one does not keep the test process alive.

    On a free-threaded build, fail if the GIL is on: these tests would pass without
    testing anything. Any extension module imported before can turn it on.
    """
    if sysconfig.get_config_var('Py_GIL_DISABLED'):
        assert not sys._is_gil_enabled(), "the GIL is on"
    threads = [threading.Thread(target=target, args=(i,), daemon=True)
               for i in range(num_threads)]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + timeout
    for thread in threads:
        thread.join(timeout=max(0, deadline - time.monotonic()))
    hung = [thread.name for thread in threads if thread.is_alive()]
    assert not hung, f"threads did not finish in {timeout} s: {hung}"


@free_threaded_build_required
@pytest.mark.mssql_server_required
class FreeThreadedTests(unittest.TestCase):
    """Test free-threaded specific behavior."""

    def test_concurrent_connections(self):
        """Test multiple concurrent connections without GIL."""
        num_threads = 20
        results = []
        exceptions = []

        def connect_and_query(thread_id):
            try:
                with mssqlconn() as mssql:
                    for i in range(100):
                        result = mssql.execute_scalar('SELECT %d * %d', (thread_id, i))
                        assert result == thread_id * i
                    results.append(thread_id)
            except Exception as exc:
                exceptions.append(exc)

        run_threads(connect_and_query, num_threads)

        self.assertEqual(exceptions, [])
        self.assertEqual(len(results), num_threads)

    def test_concurrent_bulk_copy(self):
        """Test concurrent bulk copy operations."""
        num_threads = 10
        rows_per_thread = 100
        exceptions = []

        def bulk_copy_thread(thread_id):
            try:
                with pymssqlconn() as conn:
                    conn._conn.execute_non_query(
                        f"CREATE TABLE free_threaded_test_{thread_id} "
                        f"(id INT, value VARCHAR(50))"
                    )

                    rows = [(i, f"value_{i}") for i in range(rows_per_thread)]
                    conn.bulk_copy(f"free_threaded_test_{thread_id}", rows)

                    conn._conn.execute_query(
                        f"SELECT COUNT(*) FROM free_threaded_test_{thread_id}"
                    )
                    count = tuple(conn._conn)[0][0]
                    assert count == rows_per_thread

                    conn._conn.execute_non_query(
                        f"DROP TABLE free_threaded_test_{thread_id}"
                    )
            except Exception as exc:
                exceptions.append(exc)

        run_threads(bulk_copy_thread, num_threads)

        self.assertEqual(exceptions, [])

    def test_concurrent_queries(self):
        """Test concurrent query execution."""
        num_threads = 15
        queries_per_thread = 50
        exceptions = []

        def query_thread(thread_id):
            try:
                with mssqlconn() as mssql:
                    for i in range(queries_per_thread):
                        result = mssql.execute_scalar(
                            'SELECT %d + %d + %d', (thread_id, i, thread_id * i)
                        )
                        expected = thread_id + i + thread_id * i
                        assert result == expected
            except Exception as exc:
                exceptions.append(exc)

        run_threads(query_thread, num_threads)

        self.assertEqual(exceptions, [])

    def test_connection_pool_simulation(self):
        """Simulate connection pool usage without GIL."""
        pool_size = 5
        num_operations = 100
        exceptions = []

        # A connection must not be used by two threads at the same time, so the pool
        # lends each one to a single thread.
        pool = queue.Queue()
        for _ in range(pool_size):
            pool.put(mssqlconn())

        def pool_operation(op_id):
            try:
                conn = pool.get()
                try:
                    result = conn.execute_scalar('SELECT %d', (op_id,))
                finally:
                    pool.put(conn)
                assert result == op_id
            except Exception as exc:
                exceptions.append(exc)

        try:
            run_threads(pool_operation, num_operations)
        finally:
            # Only those in the pool: a hung thread still uses the one it took.
            with contextlib.suppress(queue.Empty):
                while True:
                    pool.get_nowait().close()

        self.assertEqual(exceptions, [])

    def test_shared_resource_safety(self):
        """Test that shared resources are accessed safely."""
        # Rapid connect/close from many threads exercises the code that
        # registers a connection with the DB-Library error/message handlers.
        num_threads = 20
        exceptions = []

        def connection_lifecycle(thread_id):
            try:
                # Create and close connections rapidly
                for i in range(10):
                    conn = mssqlconn()
                    result = conn.execute_scalar('SELECT %d', (thread_id * 10 + i))
                    assert result == thread_id * 10 + i
                    conn.close()
            except Exception as exc:
                exceptions.append(exc)

        run_threads(connection_lifecycle, num_threads)

        self.assertEqual(exceptions, [])


@free_threaded_build_required
@pytest.mark.mssql_server_required
class FreeThreadedStressTests(unittest.TestCase):
    """Stress tests for free-threaded builds."""

    @pytest.mark.slow
    def test_high_concurrency(self):
        """Test with very high concurrency."""
        num_threads = 50
        operations_per_thread = 20
        exceptions = []

        def high_concurrency_op(thread_id):
            try:
                with mssqlconn() as mssql:
                    for i in range(operations_per_thread):
                        result = mssql.execute_scalar(
                            'SELECT %d * %d', (thread_id, i)
                        )
                        assert result == thread_id * i
            except Exception as exc:
                exceptions.append(exc)

        run_threads(high_concurrency_op, num_threads)

        self.assertEqual(exceptions, [])


@pytest.mark.mssql_server_required
def test_concurrent_errors_reach_their_own_connection():
    """Server errors raised concurrently are reported on the connection that caused them.

    Characterization test for handler routing: it passes both before and after
    the handler lookup moves to DB-Library user data. It runs on every build;
    with the GIL the threads still overlap while dbsqlok() waits without it.
    """
    import re

    from pymssql import _mssql

    num_threads = 8
    iterations = 25
    problems = []

    def raise_errors(thread_id):
        tag = 'conn-%d' % thread_id
        try:
            with mssqlconn() as mssql:
                for _ in range(iterations):
                    try:
                        mssql.execute_non_query('RAISERROR(%s, 16, 1)', (tag,))
                    except _mssql.MSSQLDatabaseException as exc:
                        text = exc.text
                        tags = set(re.findall(r'conn-\d+', text))
                        if tags != {tag}:
                            problems.append((tag, text))
                    else:
                        problems.append((tag, 'no exception raised'))
        except Exception as exc:
            problems.append((tag, repr(exc)))

    run_threads(raise_errors, num_threads)

    assert problems == []
