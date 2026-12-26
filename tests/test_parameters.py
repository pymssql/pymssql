# -*- coding: utf-8 -*-
"""
Test parameters substitution.
"""

import decimal

import pytest

from .helpers import eq_

from pymssql._mssql import substitute_params


def test_no_params():
    res = substitute_params(
        'SELECT * FROM employees')
    eq_(res, b'SELECT * FROM employees')


@pytest.mark.parametrize('val', (0, 13))
def test_single_int(val):
    res = substitute_params(
        'SELECT * FROM employees WHERE id = %s', val)
    eq_(res, b'SELECT * FROM employees WHERE id = %d' % val)


@pytest.mark.parametrize('val', (b'', b'John Doe'))
def test_single_bytes(val):
    res = substitute_params(
        'SELECT * FROM empl WHERE name = %s', val)
    eq_(res, b"SELECT * FROM empl WHERE name = '%s'" % val)


@pytest.mark.parametrize('val', ('', 'John Doe'))
def test_single_str(val):

    res = substitute_params(
        'SELECT * FROM empl WHERE name = %s', val)
    eq_(res, b"SELECT * FROM empl WHERE name = N'%s'" % val.encode('utf-8'))


@pytest.mark.parametrize('val', (None, 'John Doe'))
def test_single_null(val):

    res = substitute_params(
        'INSERT INTO empl VALUES (%s)', val)
    v = b"NULL"
    if val is not None:
        v =b"N'%s'" % val.encode('utf-8')
    eq_(res, b"INSERT INTO empl VALUES (%s)" % v)


def test_param_quote():
    res = substitute_params(
        'SELECT * FROM empl WHERE name = %s',
        b"John's Doe")
    eq_(res, b"SELECT * FROM empl WHERE name = 'John''s Doe'")

    res = substitute_params(
        'SELECT * FROM empl WHERE name = %s',
        "John's Doe")
    eq_(res, b"SELECT * FROM empl WHERE name = N'John''s Doe'")


def test_unicode_params():
    res = substitute_params(
        'SELECT * FROM \u0394 WHERE name = %s',
        '\u03A8'
    )
    eq_(res, b"SELECT * FROM \xce\x94 WHERE name = N'\xce\xa8'")
    res = substitute_params(u"testing ascii (\u0105\u010D\u0119) 1=%d 'one'=%s", (1, 'str'))
    eq_(res, b"testing ascii (\xc4\x85\xc4\x8d\xc4\x99) 1=1 'one'=N'str'")


def test_single_param_with_d():
    res = substitute_params(
        'SELECT * FROM employees WHERE id = %d',
        13)
    eq_(res, b'SELECT * FROM employees WHERE id = 13')


def test_keyed_param_with_d():
    res = substitute_params(
        'SELECT * FROM employees WHERE id = %(emp_id)d',
        {'emp_id': 13})
    eq_(res, b'SELECT * FROM employees WHERE id = 13')

def test_keyed_tuple_param():
    res = substitute_params(
        'SELECT * FROM employees WHERE id IN %(emp_ids)d',
        {'emp_ids': (13, 31)})
    eq_(res, b'SELECT * FROM employees WHERE id IN (13,31)')
    res = substitute_params(
        'SELECT * FROM employees WHERE id IN %(emp_ids)d',
        {'emp_ids': (b'13', b'31')})
    eq_(res, b"SELECT * FROM employees WHERE id IN ('13','31')")
    res = substitute_params(
        'SELECT * FROM employees WHERE id IN %(emp_ids)d',
        {'emp_ids': ('13', '31')})
    eq_(res, b"SELECT * FROM employees WHERE id IN (N'13',N'31')")


def test_percent_not_touched_with_no_params():
    sql = "SELECT COUNT(*) FROM employees WHERE name LIKE 'J%'"
    res = substitute_params(sql)
    eq_(res, sql.encode('utf8'))


def test_tuple_with_in():
    res = substitute_params(
        'SELECT * FROM empl WHERE id IN %s',
        ((5, 6),))
    eq_(res, b"SELECT * FROM empl WHERE id IN (5,6)")

    res = substitute_params(
        'SELECT * FROM empl WHERE id IN %s',
        ((b'foo', b'bar'),))
    eq_(res, b"SELECT * FROM empl WHERE id IN ('foo','bar')")

    res = substitute_params(
        'SELECT * FROM empl WHERE id IN %s',
        (('foo', 'bar'),))
    eq_(res, b"SELECT * FROM empl WHERE id IN (N'foo',N'bar')")

    # single item
    res = substitute_params(
        'SELECT * FROM empl WHERE id IN %s',
        ((b'foo',),))
    eq_(res, b"SELECT * FROM empl WHERE id IN ('foo')")

    res = substitute_params(
        'SELECT * FROM empl WHERE id IN %s',
        (('foo',),))
    eq_(res, b"SELECT * FROM empl WHERE id IN (N'foo')")


def test_percent_in_param():
    res = substitute_params(
        'SELECT * FROM empl WHERE name LIKE %s',
        b'J%')
    eq_(res, b"SELECT * FROM empl WHERE name LIKE 'J%'")

    res = substitute_params(
        'SELECT * FROM empl WHERE name LIKE %s',
        'J%')
    eq_(res, b"SELECT * FROM empl WHERE name LIKE N'J%'")


def test_single_dict_params():
    res = substitute_params(
        'SELECT * FROM cust WHERE salesrep = %(name)s',
        {'name': b'John Doe'})
    eq_(res, b"SELECT * FROM cust WHERE salesrep = 'John Doe'")

    res = substitute_params(
        'SELECT * FROM cust WHERE salesrep = %(name)s',
        {'name': 'John Doe'})
    eq_(res, b"SELECT * FROM cust WHERE salesrep = N'John Doe'")


def test_weird_key_names_dict_params():
    res = substitute_params(
        'SELECT * FROM cust WHERE salesrep = %(n %s ##ame)s',
        {'n %s ##ame': b'John Doe'})
    eq_(res, b"SELECT * FROM cust WHERE salesrep = 'John Doe'")

    res = substitute_params(
        'SELECT * FROM cust WHERE salesrep = %(n %s ##ame)s',
        {'n %s ##ame': 'John Doe'})
    eq_(res, b"SELECT * FROM cust WHERE salesrep = N'John Doe'")


def test_multi_dict_params():
    res = substitute_params(
        'SELECT * FROM empl '
        'WHERE (name = %(name)s AND city = %(city)s) '
        'OR supervisor = %(name)s',
        {'name': b'John Doe', 'city': b'Nowhere'})
    eq_(res, b"SELECT * FROM empl "
             b"WHERE (name = 'John Doe' AND city = 'Nowhere') "
             b"OR supervisor = 'John Doe'")

    res = substitute_params(
        'SELECT * FROM empl '
        'WHERE (name = %(name)s AND city = %(city)s) '
        'OR supervisor = %(name)s',
        {'name': 'John Doe', 'city': 'Nowhere'})
    eq_(res, b"SELECT * FROM empl "
             b"WHERE (name = N'John Doe' AND city = N'Nowhere') "
             b"OR supervisor = N'John Doe'")


def test_single_and_tuple():
    res = substitute_params(
        'SELECT * FROM cust '
        'WHERE salesrep = %s AND id IN %s',
        (b'John Doe', (1, 2, 3)))
    eq_(res, b"SELECT * FROM cust "
             b"WHERE salesrep = 'John Doe' AND id IN (1,2,3)")

    res = substitute_params(
        'SELECT * FROM cust '
        'WHERE salesrep = %s AND id IN %s',
        ('John Doe', (1, 2, 3)))
    eq_(res, b"SELECT * FROM cust "
             b"WHERE salesrep = N'John Doe' AND id IN (1,2,3)")


def test_bare_percent_position():
    res = substitute_params('select 5 % %s', 3)
    eq_(res, b"select 5 % 3")


def test_bare_percent_dict():
    res = substitute_params('select 5 % %(divisor)s', {'divisor': 3})
    eq_(res, b"select 5 % 3")


def test_missing_dict_param():
    expected_err = 'params dictionary did not contain value for placeholder'

    try:
        substitute_params(
            'SELECT * FROM cust WHERE salesrep = %(name)s',
            {'foobar': 'John Doe'})
        assert False, \
            'expected exception b/c dict did not contain replacement value'
    except ValueError as exc:
        if expected_err not in str(exc):
            raise


def test_too_many_params():
    try:
        substitute_params(
            'SELECT * FROM cust WHERE salesrep = %s and foo = %s',
            ('bar',))
        assert False, 'expected exception b/c too many params in sql'
    except ValueError as exc:
        if 'more placeholders in sql than params available' not in str(exc):
            raise


@pytest.mark.parametrize('val, text', (
    (-1, b'-1'), (-1.5, b'-1.5'), (decimal.Decimal('-1.5'), b'-1.5')))
@pytest.mark.parametrize('charset', ('utf-8', 'cp932'))
def test_negative_number_after_minus_sign(val, text, charset):
    # "--" would start a comment
    res = substitute_params('SELECT 5-%s, %s', (val, 'str'), charset=charset)
    eq_(res, b"SELECT 5- " + text + b", N'str'")
    res = substitute_params('SELECT 5-%d, %s, 5-%d', (val, 'str', val), charset=charset)
    eq_(res, b"SELECT 5- " + text + b", N'str', 5- " + text)
    res = substitute_params('SELECT %s-%s', (val, val), charset=charset)
    eq_(res, b"SELECT " + text + b"- " + text)
    res = substitute_params(
        'SELECT 5-%(num)s, %(str)s, 5-%(num)s', {'num': val, 'str': 'str'}, charset=charset)
    eq_(res, b"SELECT 5- " + text + b", N'str', 5- " + text)


def test_numbers_that_need_no_space():
    res = substitute_params('SELECT 5-%s, 5 - %s, 5+%s, %s', (1, -1, -1, -1))
    eq_(res, b"SELECT 5-1, 5 - -1, 5+-1, -1")


@pytest.mark.mssql_server_required
def test_negative_number_after_minus_sign_on_server(mssql_conn):
    text = 'x\n, 3 AS extra --'
    mssql_conn.execute_query('SELECT 5-%s AS diff, %s AS str', (-2, text))
    rows = [{k: v for k, v in row.items() if isinstance(k, str)} for row in mssql_conn]
    eq_(rows, [{'diff': 7, 'str': text}])
