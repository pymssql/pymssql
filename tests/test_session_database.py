# -*- coding: utf-8 -*-
"""
Test the per-session test database set up in conftest.py.
"""

import logging
import os

import pytest

import tests.helpers as th

pytestmark = pytest.mark.mssql_server_required

log = logging.getLogger(__name__)


@pytest.fixture
def conn():
    conn = th.mssqlconn()
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture
def session_database():
    name = th.config.session_database
    log.debug("Session database: %s (configured database: %s)",
              name, th.config.configured_database)
    if name is None:
        pytest.skip("Fallback mode: no CREATE DATABASE permission")
    return name


def test_connections_use_configured_name(conn):
    assert conn.execute_scalar("SELECT DB_NAME()") == th.config.database


def test_session_database_name(session_database):
    worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
    assert session_database.startswith(th.SESSION_DATABASE_PREFIX)
    assert f"_{worker}_" in session_database
    assert session_database != th.config.configured_database
    assert th.config.database == session_database


def test_session_database_exists(conn, session_database):
    count = conn.execute_scalar(
        "SELECT COUNT(*) FROM sys.databases WHERE name = %s", (session_database,))
    assert count == 1
