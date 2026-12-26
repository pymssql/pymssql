"""
encryption='strict': TLS from the first byte and TDS 8.0.

A local server that does the TLS handshake and answers the login is used, because
SQL Server supports this only since 2022.
"""

import pathlib
import ssl

import pytest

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
