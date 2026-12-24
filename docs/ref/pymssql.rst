============================
``pymssql`` module reference
============================

.. autocython:: pymssql._pymssql

.. currentmodule:: pymssql

Complete documentation of ``pymssql`` module classes, methods and properties.

Module-level symbols
====================

.. cython:autodata:: pymssql.__version__
   :no-value:

.. cython:autodata:: pymssql.__full_version__
   :no-value:

.. cython:autodata:: pymssql.VERSION
   :no-value:

.. cython:autodata:: pymssql.apilevel

.. cython:autodata:: pymssql.paramstyle

.. cython:autodata:: pymssql.threadsafety

Functions
=========

.. cython:autofunction:: pymssql.connect

   .. note::
      If you need to connect to Azure read the relevant :doc:`topic </azure>`.

   .. warning::
      The *tds_version* parameter defaults to ``None`` since version 2.2.0; in
      version 2.1.2 the default was ``'7.1'``. With ``None`` pymssql does not choose
      a TDS protocol version: it comes from the FreeTDS configuration (see `here
      <http://www.freetds.org/userguide/freetdsconf.htm#TAB.FREETDS.CONF>`__ and
      `here <http://www.freetds.org/userguide/envvar.htm>`__) or from the FreeTDS
      default. Pass *tds_version* or configure FreeTDS when you need a specific
      version.

      Because the version can be set from Python, a connection can be configured
      completely in Python code, without a stanza for the server in
      ``freetds.conf`` or without a ``freetds.conf`` file at all.

.. cython:autofunction:: pymssql.get_dbversion

.. cython:autodata:: pymssql.get_freetds_version

.. cython:autofunction:: pymssql.set_max_connections

.. cython:autofunction:: pymssql.get_max_connections

.. autocython:: pymssql._pymssql
   :members: set_wait_callback

.. cython:autofunction:: pymssql.version_info

``Connection`` class
====================

.. cython:autoclass:: pymssql.Connection
   :members:

``Cursor`` class
================

.. cython:autoclass:: pymssql.Cursor
   :members:
   :special-members: __iter__, __next__
   :exclude-members: getrow

Type codes
----------

The second item of each column in :attr:`.Cursor.description` is a type code. Compare
it with the type objects of the module, for example
``cursor.description[0][1] == pymssql.NUMBER``.

====  ====================  =================================================================================
Code  Type object           SQL Server types
====  ====================  =================================================================================
1     ``pymssql.STRING``    ``char``, ``varchar``, ``text``, ``nchar``, ``nvarchar``, ``ntext``, ``xml``
2     ``pymssql.BINARY``    ``binary``, ``varbinary``, ``image``, ``timestamp`` and all types not listed here
3     ``pymssql.NUMBER``    ``bit``, ``tinyint``, ``smallint``, ``int``, ``bigint``, ``real``, ``float``
4     ``pymssql.DATETIME``  ``datetime``, ``smalldatetime``
5     ``pymssql.DECIMAL``   ``decimal``, ``numeric``, ``money``, ``smallmoney``
====  ====================  =================================================================================

``date``, ``time``, ``datetime2`` and ``datetimeoffset`` columns have the type code
of ``pymssql.BINARY``, not of ``pymssql.DATETIME``.

``output`` class
================

.. cython:autoclass:: pymssql.output

Exceptions
==========

.. autoexception:: Warning
   :show-inheritance:

.. autoexception:: Error
   :show-inheritance:

.. autoexception:: InterfaceError
   :show-inheritance:

.. autoexception:: DatabaseError
   :show-inheritance:

.. autoclass:: ServerMessage

.. autoexception:: DataError
   :show-inheritance:

.. autoexception:: OperationalError
   :show-inheritance:

.. autoexception:: IntegrityError
   :show-inheritance:

.. autoexception:: InternalError
   :show-inheritance:

.. autoexception:: ProgrammingError
   :show-inheritance:

.. autoexception:: NotSupportedError
   :show-inheritance:

.. autoexception:: ColumnsWithoutNamesError
   :show-inheritance:
   :members:
