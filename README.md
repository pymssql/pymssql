# pymssql - DB-API interface to Microsoft SQL Server

[![Build status](https://github.com/pymssql/pymssql/actions/workflows/build_wheels.yml/badge.svg)](https://github.com/pymssql/pymssql/actions/workflows/build_wheels.yml)
[![PyPI downloads](https://img.shields.io/pypi/dm/pymssql.svg)](https://pypi.org/project/pymssql/)
[![PyPI version](https://img.shields.io/pypi/v/pymssql.svg)](https://pypi.org/project/pymssql/)

A simple database interface for [Python](http://www.python.org/) that builds on top of
[FreeTDS](http://www.freetds.org/) to provide a Python DB-API
([PEP-249](http://www.python.org/dev/peps/pep-0249/)) interface to
[Microsoft SQL Server](http://www.microsoft.com/sqlserver/).

Detailed information on pymssql is available on the website:

[pymssql.readthedocs.io](https://pymssql.readthedocs.io/en/stable/)

New development is happening on GitHub at:

[github.com/pymssql/pymssql](https://github.com/pymssql/pymssql)

There is a Google Group for discussion at:

[groups.google.com](https://groups.google.com/forum/?fromgroups#!forum/pymssql)

## Getting started

pymssql wheels are available from PyPi. To install it run:

```bash
pip install -U pip
pip install pymssql
```

Most of the times this should be all what's needed.
The official pymssql wheels bundle a static copy of FreeTDS
and have SSL support so they can be used to connect to Azure.

> **Note:** On some Linux distributions `pip` version is too old to support all
> the flavors of manylinux wheels, so upgrading `pip` is necessary.
> An example of such distributions would be Ubuntu 18.04 or
> Python3.6 module in RHEL8 and CentOS8.

## Basic example

```python
conn = pymssql.connect(server, user, password, "tempdb")
cursor = conn.cursor(as_dict=True)

cursor.execute('SELECT * FROM persons WHERE salesrep=%s', 'John Doe')
for row in cursor:
    print("ID=%d, Name=%s" % (row['id'], row['name']))

conn.close()
```
