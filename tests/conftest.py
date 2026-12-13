# -*- coding: utf-8 -*-
"""
Pytest configuration.
"""

import decimal
import logging
import os
from configparser import ConfigParser

import pytest

import tests.helpers as th
from .helpers import (
    clear_db,
    close_test_server,
    connect_test_server,
    create_session_database,
    drop_session_database,
    session_database_name,
    sweep_orphan_session_databases,
)

log = logging.getLogger(__name__)

cdir = os.path.dirname(__file__)
cfgpath = os.path.join(cdir, 'tests.cfg')

@pytest.fixture(scope="module")
def mssql_conn():
    return th.mssqlconn()

_parser = ConfigParser({
    'server': 'localhost',
    'username': 'sa',
    'password': 'sqlServerPassw0rd',
    'database': 'tempdb',
    'port': '1433',
    'ipaddress': '127.0.0.1',
    'instance': '',
})

optional_markers = {
    "slow": {"help": "Skip long tests",
             "marker-descr": "Mark tests that run longer than ~3 seconds",
             "skip-reason": "Test runs too long."},
    "mssql_server_required": {"help": "Skip tests that require MSSQL server",
             "marker-descr": "Mark tests that require MSSQL server",
             "skip-reason": "Test only runs if MSSQL server is available."},
    # add further markers here
}

def pytest_addoption(parser):
    parser.addoption(
        "--pymssql-section",
        type=str,
        default=os.environ.get('PYMSSQL_TEST_CONFIG', None),
        help="The name of the section to use from tests.cfg"
    )
    for marker, info in optional_markers.items():
        parser.addoption("--skip-{}".format(marker.replace('_','-')), action="store_true",
                         default=False, help=info['help'])

def pytest_configure(config):
    section = config.getoption('--pymssql-section')
    if section is not None:
        if not os.path.exists(cfgpath):
            raise ValueError(f"Config file '{cfgpath}' dos not exist.")
        _parser.read(cfgpath)
        if not _parser.has_section(section):
            raise ValueError('the tests.cfg file does not have section: %s' % section)
    else:
        section = 'DEFAULT'

    th.config.server = os.getenv('PYMSSQL_TEST_SERVER') or _parser.get(section, 'server')
    th.config.user = os.getenv('PYMSSQL_TEST_USERNAME') or _parser.get(section, 'username')
    th.config.password = os.getenv('PYMSSQL_TEST_PASSWORD') or _parser.get(section, 'password')
    th.config.database = os.getenv('PYMSSQL_TEST_DATABASE') or _parser.get(section, 'database')
    th.config.port = os.getenv('PYMSSQL_TEST_PORT') or _parser.get(section, 'port')
    th.config.ipaddress = os.getenv('PYMSSQL_TEST_IPADDRESS') or _parser.get(section, 'ipaddress')
    th.config.instance = os.getenv('PYMSSQL_TEST_INSTANCE') or _parser.get(section, 'instance')
    th.config.orig_decimal_prec = decimal.getcontext().prec
    th.config.configured_database = th.config.database
    th.config.session_database = None

    for marker, info in optional_markers.items():
        config.addinivalue_line("markers",
                                "{}: {}".format(marker, info['marker-descr']))


def pytest_sessionstart(session):
    """Give this pytest process its own database.

    Runs here rather than in pytest_configure: the logging plugin is set up after
    our pytest_configure, and ``pytest --help`` runs pytest_configure without
    starting a session. It still runs before collection, so tests that read
    ``th.config.database`` at import time see the new name.
    """
    config = session.config
    worker = getattr(config, "workerinput", {}).get("workerid", "main")

    # Same test as xdist.is_xdist_controller(): the controller runs no tests.
    if not hasattr(config, "workerinput") and \
            getattr(config.option, "dist", "no") != "no":
        log.info("Test database mode: xdist-controller (the workers create theirs)")
        return

    if not connect_test_server():
        log.info("Test database mode: no-server (worker %s)", worker)
        return

    name = session_database_name()
    if create_session_database(name):
        th.config.database = name
        th.config.session_database = name
        log.info("Test database mode: session (worker %s, database %s)", worker, name)
        sweep_orphan_session_databases()
        return

    log.warning("Test database mode: fallback (worker %s). Using configured "
                "database %s; objects in it will be dropped.",
                worker, th.config.database)
    clear_db()
    if hasattr(config, "workerinput"):
        config.issue_config_time_warning(
            pytest.PytestWarning(
                "pymssql tests: CREATE DATABASE is not allowed, so all xdist "
                "workers share the configured database %r and can drop each "
                "other's tables." % th.config.database),
            stacklevel=2)


def pytest_sessionfinish(session, exitstatus):
    name = getattr(th.config, "session_database", None)
    if name:
        drop_session_database(name)
    close_test_server()


def pytest_collection_modifyitems(config, items):

    marker = "mssql_server_required"
    info = optional_markers[marker]
    if th.global_mssqlconn is None or config.getoption("--skip-{}".format(marker.replace('_','-'))):
        skip = pytest.mark.skip(reason=info['skip-reason'])
        for item in items:
            if marker in item.keywords:
                item.add_marker(skip)
    marker = "slow"
    info = optional_markers[marker]
    if th.global_mssqlconn is None or config.getoption("--skip-{}".format(marker)):
        skip = pytest.mark.skip(reason=info['skip-reason'])
        for item in items:
            if marker in item.keywords:
                item.add_marker(skip)
