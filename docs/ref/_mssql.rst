===========================
``_mssql`` module reference
===========================

.. autocython:: pymssql._mssql

.. currentmodule:: _mssql

Complete documentation of ``_mssql`` module classes, methods and properties.

Module-level symbols
====================

.. cython:autodata:: _mssql.__version__
   :no-value:

.. cython:autodata:: _mssql.__full_version__
   :no-value:

.. cython:autodata:: _mssql.VERSION
   :no-value:

Variables whose values you can change to alter behavior on a global basis:

.. cython:autodata:: _mssql.login_timeout

.. cython:autodata:: _mssql.min_error_severity

.. cython:autodata:: _mssql.wait_callback

Row formats for :meth:`MSSQLConnection.get_iterator`:

.. cython:autodata:: _mssql.ROW_FORMAT_TUPLE

.. cython:autodata:: _mssql.ROW_FORMAT_DICT

Functions
=========

.. cython:autofunction:: _mssql.connect

.. cython:autofunction:: _mssql.get_dbversion

.. cython:autofunction:: _mssql.set_max_connections

.. cython:autofunction:: _mssql.get_max_connections

.. cython:autofunction:: _mssql.set_wait_callback

``MSSQLConnection`` class
=========================

.. cython:autoclass:: _mssql.MSSQLConnection
   :members:
   :special-members: __iter__, __enter__, __exit__
   :exclude-members: format_and_run_query

   .. note::
      If you need to connect to Azure read the relevant :doc:`topic </azure>`.

   .. warning::
      The *tds_version* parameter defaults to ``None`` since version 2.2.0; from
      version 2.0.0 to 2.1.2 the default was ``'7.1'``. With ``None`` pymssql does
      not choose a TDS protocol version: it comes from the FreeTDS configuration (see
      `here <http://www.freetds.org/userguide/freetdsconf.htm#TAB.FREETDS.CONF>`__
      and `here <http://www.freetds.org/userguide/envvar.htm>`__) or from the
      FreeTDS default. Pass *tds_version* or configure FreeTDS when you need a
      specific version.

      Because the version can be set from Python, a connection can be configured
      completely in Python code, without a stanza for the server in
      ``freetds.conf`` or without a ``freetds.conf`` file at all.

``MSSQLStoredProcedure`` class
==============================

.. cython:autoclass:: _mssql.MSSQLStoredProcedure
   :members:

``datetime2`` class
===================

.. cython:autoclass:: _mssql.datetime2

Module-level exceptions
=======================

.. cython:autoexception:: _mssql.MSSQLException

.. cython:autoexception:: _mssql.MSSQLDriverException
   :show-inheritance:

.. cython:autoexception:: _mssql.MSSQLDatabaseException
   :show-inheritance:
   :members:

You can find an example of how to use this data at the bottom of :doc:`_mssql
examples page </_mssql_examples>`.
