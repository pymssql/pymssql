"""
encryption='strict': TLS from the first byte and TDS 8.0.

A local server that does the TLS handshake and answers the login is used, because
SQL Server supports this only since 2022.
"""

import pathlib
import ssl

import pytest

import pymssql
from pymssql import _mssql

from .test_connection_timeout import _TdsStub

# A self-signed certificate for localhost and its key. It protects nothing: only the
# server in this file uses it. Created with
#   openssl req -x509 -newkey rsa:2048 -nodes -days 36500 -subj /CN=localhost
#     -addext "subjectAltName=DNS:localhost,IP:127.0.0.1"
CERTIFICATE = pathlib.Path(__file__).with_name("strict_server.pem")


class _StrictStub(_TdsStub):
    """A _TdsStub that expects a TLS handshake first, as SQL Server does for TDS 8.0."""

    def __init__(self):
        super().__init__()
        self.alpn = []
        self._context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self._context.load_cert_chain(CERTIFICATE)
        self._context.set_alpn_protocols(["tds/8.0"])
        # FreeTDS before 1.6 built with GnuTLS fails when it receives a ticket.
        self._context.num_tickets = 0

    def _serve_client(self, client):
        client.settimeout(15)
        try:
            tls = self._context.wrap_socket(client, server_side=True)
        except OSError:
            client.close()
            return
        self.alpn.append(tls.selected_alpn_protocol())
        with tls:
            super()._serve_client(tls)


@pytest.fixture
def strict_server():
    with _StrictStub() as server:
        yield server


@pytest.fixture
def freetds_conf(tmp_path, monkeypatch):
    """Return a function that sets these freetds.conf lines for a server.

    They are in a section for the server: FreeTDS also reads the freetds.conf files of
    the user and the system if it finds only [global], and their values would win.
    """
    def write(server, *lines):
        section = (f"[localhost:{server.port}]", "host = localhost",
                   f"port = {server.port}")
        path = tmp_path / "freetds.conf"
        path.write_text("\n".join(section + lines) + "\n")
        monkeypatch.setenv("FREETDSCONF", str(path))
        # It would override the tds_version parameter.
        monkeypatch.delenv("TDSVER", raising=False)
    return write


def _connect(server, **kwargs):
    return _mssql.connect(server="localhost", port=str(server.port), user="u",
                          password="p", conn_properties="", **kwargs)


def _assert_tds_8(connection):
    assert connection.tds_version == 8.0
    assert connection.tds_version_tuple == (8, 0)
    # It used to be refused as a version less than 7.
    connection.init_procedure("p")


def test_strict_in_freetds_conf(strict_server, freetds_conf):
    """A connection made strict by freetds.conf reports TDS 8.0."""
    freetds_conf(strict_server, f"ca file = {CERTIFICATE}", "encryption = strict")
    connection = _connect(strict_server)
    try:
        _assert_tds_8(connection)
    finally:
        connection.close()


@pytest.mark.parametrize("tds_version", [None, "7.1", "7.4", "8.0"])
def test_strict_parameter(strict_server, freetds_conf, tds_version):
    """encryption='strict' gives TDS 8.0 for every tds_version."""
    freetds_conf(strict_server, f"ca file = {CERTIFICATE}")
    connection = _connect(strict_server, encryption="strict", tds_version=tds_version)
    try:
        _assert_tds_8(connection)
    finally:
        connection.close()
    assert strict_server.alpn == ["tds/8.0"]


def test_strict_dbapi_connect(strict_server, freetds_conf):
    """pymssql.connect() accepts encryption='strict' too."""
    freetds_conf(strict_server, f"ca file = {CERTIFICATE}")
    connection = pymssql.connect(
        server="localhost", port=str(strict_server.port), user="u", password="p",
        conn_properties="", autocommit=True, encryption="strict")
    try:
        assert connection._conn.tds_version == 8.0
    finally:
        connection.close()


@pytest.mark.parametrize("lines", [
    pytest.param((), id="untrusted"),
    pytest.param((f"ca file = {CERTIFICATE}", "certificate hostname = other.example"),
                 id="other-host-name"),
])
def test_strict_checks_certificate(strict_server, freetds_conf, lines):
    """Strict encryption refuses a wrong certificate before sending the login."""
    freetds_conf(strict_server, *lines)
    with pytest.raises(_mssql.MSSQLDatabaseException) as excinfo:
        _connect(strict_server, encryption="strict")
    assert excinfo.value.number == 20002
    assert not hasattr(strict_server, "login")


def test_tds_version_80_without_strict(freetds_conf):
    """tds_version='8.0' alone still means TDS 7.1, without TLS."""
    with _TdsStub() as server:
        freetds_conf(server)
        connection = _connect(server, tds_version="8.0")
        try:
            assert connection.tds_version == 7.1
        finally:
            connection.close()


def test_tds_version_80_in_freetds_conf(strict_server, freetds_conf):
    """'tds version = 8.0' in freetds.conf is strict, even with encryption='off'."""
    freetds_conf(strict_server, f"ca file = {CERTIFICATE}", "tds version = 8.0")
    connection = _connect(strict_server, encryption="off")
    try:
        _assert_tds_8(connection)
    finally:
        connection.close()
    assert strict_server.alpn == ["tds/8.0"]


@pytest.mark.parametrize("tds_version, expected", [("7.4", 7.4), ("8.0", 7.1)])
def test_tds_version_overrides_freetds_conf(freetds_conf, tds_version, expected):
    """The tds_version parameter turns off the 8.0 of freetds.conf, and so strict."""
    with _TdsStub() as server:
        freetds_conf(server, "tds version = 8.0")
        connection = _connect(server, tds_version=tds_version)
        try:
            assert connection.tds_version == expected
        finally:
            connection.close()


def test_default_without_freetds_conf_setting(freetds_conf):
    """encryption='default' connects, as None does. It used to fail for every server."""
    with _TdsStub() as server:
        freetds_conf(server)
        connection = _connect(server, encryption="default")
        try:
            assert connection.connected
        finally:
            connection.close()


def test_default_keeps_freetds_conf_setting(strict_server, freetds_conf):
    """encryption='default' does not weaken the encryption set in freetds.conf."""
    freetds_conf(strict_server, f"ca file = {CERTIFICATE}", "encryption = strict")
    connection = _connect(strict_server, encryption="default")
    try:
        _assert_tds_8(connection)
    finally:
        connection.close()
    assert strict_server.alpn == ["tds/8.0"]


@pytest.mark.parametrize("encryption", ["off", "request"])
def test_optional_encryption_without_tls(freetds_conf, encryption):
    """'off' and 'request' connect to a server without encryption."""
    with _TdsStub() as server:
        freetds_conf(server)
        connection = _connect(server, encryption=encryption)
        try:
            assert connection.connected
        finally:
            connection.close()


def test_require_without_tls(freetds_conf):
    """'require' refuses a server without encryption before sending the login."""
    with _TdsStub() as server:
        freetds_conf(server)
        with pytest.raises(_mssql.MSSQLDatabaseException):
            _connect(server, encryption="require")
        assert not hasattr(server, "login")
