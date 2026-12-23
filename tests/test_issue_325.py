"""Logins work with long and non-ASCII passwords and with '@' in the user name.

Issues:

- https://github.com/pymssql/pymssql/issues/325 -- passwords of 31 characters and
  more
- https://github.com/pymssql/pymssql/issues/626 -- a password with a section sign
- https://github.com/pymssql/pymssql/issues/911 -- '@' in the user name. Only
  that pymssql passes the name unchanged is tested here; the report is about
  Azure, which is not.
"""

import time
import uuid

import pymssql
import pytest

from .helpers import config, pymssqlconn

pytestmark = pytest.mark.mssql_server_required

SECTION_SIGN = "Pa\u00a7\u00a7w0rd\u00a7"

LOGIN_IN_USE = 15434


@pytest.fixture
def conn():
    # A login must be committed before another connection can use it.
    with pymssqlconn(autocommit=True) as connection:
        yield connection


def drop_login(cursor, name, timeout=10):
    """Drop a login, waiting for the server to end its last session.

    The server may still be ending a session after the client has closed it.
    """
    deadline = time.monotonic() + timeout
    while True:
        try:
            cursor.execute(f"DROP LOGIN [{name}]")
            return
        except pymssql.OperationalError as exc:
            if exc.args[0] != LOGIN_IN_USE or time.monotonic() > deadline:
                raise
        time.sleep(0.1)


@pytest.fixture
def create_login(conn):
    """Create logins with unique names; drop them after the test."""
    cursor = conn.cursor()
    cursor.execute("SELECT HAS_PERMS_BY_NAME(NULL, NULL, 'ALTER ANY LOGIN')")
    if not cursor.fetchone()[0]:
        pytest.skip("The test login may not create logins")
    created = []

    def create(suffix, password):
        name = f"pymssql_test_{uuid.uuid4().hex[:8]}{suffix}"
        # CREATE LOGIN takes no parameters; both values are test constants.
        cursor.execute(f"CREATE LOGIN [{name}] WITH PASSWORD = N'{password}', "
                       "CHECK_POLICY = OFF")
        created.append(name)
        return name

    yield create
    for name in created:
        drop_login(cursor, name)


def assert_logs_in(user, password, **kwargs):
    # A direct connect: the credentials are what is tested.
    with pymssql.connect(server=config.server, port=config.port, user=user,
                         password=password, database="tempdb", **kwargs) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT SUSER_SNAME()")
            assert cursor.fetchone()[0] == user


@pytest.mark.parametrize("suffix, password", [
    ("", "Aa1" + "b" * 28),
    ("", "Aa1" + "b" * 29),
    ("", "Aa1" + "b" * 97),
    ("", "Aa1" + "b" * 125),
    ("", SECTION_SIGN),
    ("@example.com", "Aa1bcdefgh!"),
], ids=["31-chars", "32-chars", "100-chars", "128-chars", "section-sign", "at-in-user"])
def test_login_credentials(create_login, suffix, password):
    assert_logs_in(create_login(suffix, password), password)


@pytest.mark.parametrize("charset", ["", None, "CP1252"])
def test_section_sign_with_other_client_charset(create_login, tmp_path, monkeypatch,
                                                charset):
    """The password is sent right whatever freetds.conf sets as client charset."""
    conf = tmp_path / "freetds.conf"
    conf.write_text("[global]\n\tclient charset = ISO-8859-1\n")
    monkeypatch.setenv("FREETDSCONF", str(conf))

    assert_logs_in(create_login("", SECTION_SIGN), SECTION_SIGN, charset=charset)


@pytest.mark.parametrize("charset", ["", None])
def test_empty_charset_means_utf8(charset):
    with pymssql.connect(server=config.server, port=config.port, user=config.user,
                         password=config.password, charset=charset) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT %s", ("\u00a7",))
            assert cursor.fetchone()[0] == "\u00a7"
        assert connection._conn.charset == "UTF-8"
