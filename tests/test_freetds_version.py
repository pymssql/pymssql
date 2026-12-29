"""
Test the check of the FreeTDS version.
"""

import pytest

from pymssql import _mssql


@pytest.mark.parametrize("version", [
    "freetds v1.6.5",
    "freetds v1.6.10",
    "freetds v1.7",
    "freetds v1.7.dev.20261010",
    "freetds v2.0rc1",
    "another DB-Library 1.0",
])
def test_accepted(version):
    _mssql._check_freetds_version(version)


@pytest.mark.parametrize("version", [
    "freetds v0.95",
    "freetds v1.5.19",
    "freetds v1.6",
    "freetds v1.6rc1",
    "freetds v1.6.4",
])
def test_too_old(version):
    with pytest.raises(ImportError, match=r"needs FreeTDS 1\.6\.5 or newer, found: " + version):
        _mssql._check_freetds_version(version)


def test_installed():
    _mssql._check_freetds_version(_mssql.get_dbversion())
