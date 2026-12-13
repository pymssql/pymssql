# -*- coding: utf-8 -*-
"""
Test switching and printing the current database.
"""

import pytest
from pymssql import _mssql

from .helpers import config

@pytest.mark.mssql_server_required
@pytest.mark.parametrize("db", [
    # The configured database is read at run time: with per-session test databases
    # its name differs between xdist workers, and xdist requires the same test ids
    # on every worker.
    pytest.param(None, id="configured"),
    'master',
    'tempdb',
    'msdb',
    'model',
])
def test_connect_cur_db_name(db):
    if db is None:
        db = config.database
    conn = _mssql.connect(
        server = config.server,
        port = config.port,
        user = config.user,
        password = config.password,
        database = db,
    )
    connDBName = conn.execute_scalar("SELECT DB_NAME() AS myDB")
    assert db == connDBName
    assert conn.cur_db_name() == connDBName
    conn.close()

@pytest.mark.mssql_server_required
def test_select_db():
    conn = _mssql.connect(
        server = config.server,
        port = config.port,
        user = config.user,
        password = config.password,
        database = config.database,
    )
    for db in ['master', 'model', 'msdb', 'tempdb']:
        conn.select_db(db)
        connDBName = conn.execute_scalar("SELECT DB_NAME() AS myDB")
        assert connDBName == db
        assert conn.cur_db_name() == db
    conn.close()
