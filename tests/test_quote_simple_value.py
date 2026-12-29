"""
Test parameters substitution.
"""

import datetime
import decimal

import pytest

from pymssql._mssql import quote_simple_value, datetime2


def test_none():
    res = quote_simple_value(None)
    assert res == b'NULL'


@pytest.mark.parametrize('val', (0, 13))
def test_int(val):
    res = quote_simple_value(val)
    assert res == f"{val}".encode('utf-8')


@pytest.mark.parametrize('val', (0.0, 3.14))
def test_float(val):
    res = quote_simple_value(val)
    assert res == f"{val}".encode('utf-8')


@pytest.mark.parametrize('val', (True, False))
def test_bool(val):
    res = quote_simple_value(val)
    assert res == f"{int(val)}".encode('utf-8')


@pytest.mark.parametrize('val', (0.123, 13.789))
def test_decimal(val):
    res = quote_simple_value(decimal.Decimal(val))
    assert res == f"{decimal.Decimal(val)}".encode('utf-8')


@pytest.mark.parametrize('val, expected', (
    ('-0.000000000000000001', b'-0.000000000000000001'),  # str() is '-1E-18'
    ('1E-7', b'0.0000001'),
    ('1E+2', b'100'),
    ('1.5E+20', b'150000000000000000000'),
    ('-0E-30', b'-0.000000000000000000000000000000'),
    ('12345678901234567890.123456789012345678',
     b'12345678901234567890.123456789012345678'),
))
def test_decimal_is_never_a_float_literal(val, expected):
    res = quote_simple_value(decimal.Decimal(val))
    assert res == expected
    assert b'E' not in res
    assert decimal.Decimal(res.decode()) == decimal.Decimal(val)


@pytest.mark.parametrize('val', ('1E-40', '1E+40', 'NaN', 'Infinity'))
def test_decimal_outside_sql_server_decimal_range_is_unchanged(val):
    # 38 digits is the maximum DECIMAL precision; SQL Server rejects longer
    # decimal literals, so these keep their previous spelling.
    res = quote_simple_value(decimal.Decimal(val))
    assert res == str(decimal.Decimal(val)).encode()


def test_uuid():
    u = '3cde0c92-2674-481f-8fd4-feacf98d8504'
    res = quote_simple_value(u)
    assert res == f"N'{u}'".encode('utf-8')


@pytest.mark.parametrize('val', ('Фрязино', 'Здравствуй Мир'))
def test_str(val):
    res = quote_simple_value(val)
    assert res == f"N'{val}'".encode('utf-8')


@pytest.mark.parametrize('val', (b"Hello", b"Hello 'World!'"))
def test_bytes(val):
    res = quote_simple_value(val)
    assert res == b"'%s'"%(val.replace(b"'", b"''"))


@pytest.mark.parametrize('val', (
                         datetime.date(1, 2, 3),
                         datetime.date(2024, 3, 24)))
def test_date(val):
    res = quote_simple_value(val)
    assert res == f"'{val.year:04}-{val.month:02d}-{val.day:02d}'".encode()

@pytest.mark.parametrize('val', (
                         datetime.time(0, 0, 0, 1),
                         datetime.time(0, 0, 1),
                         datetime.time(1, 2, 59),
                         datetime.time(23, 3, 24)))
def test_time(val):
    res = quote_simple_value(val)
    assert res == f"'{val.hour:02d}:{val.minute:02d}:{val.second:02d}" \
                  f".{val.microsecond:06}'".encode()


@pytest.mark.parametrize('val', (
                         datetime.datetime(1, 2, 3, 23, 3, 59),
                         datetime.datetime(2024, 3, 24, 0, 0, 1)))
def test_datetime(val):
    res = quote_simple_value(val)
    assert res == f"'{val.year:04}-{val.month:02d}-{val.day:02d}" \
                  f" {val.hour:02d}:{val.minute:02d}:{val.second:02d}" \
                  f".{(val.microsecond // 1000):03d}'".encode()


@pytest.mark.parametrize('val', (
                         datetime.datetime(1, 2, 3, 23, 3, 59),
                         datetime.datetime(2024, 3, 24, 0, 0, 1)))
def test_datetime_use_datetime2(val):
    res = quote_simple_value(val, use_datetime2=True)
    assert res == f"'{val.year:04}-{val.month:02d}-{val.day:02d}" \
                  f" {val.hour:02d}:{val.minute:02d}:{val.second:02d}" \
                  f".{val.microsecond:06}'".encode()

@pytest.mark.parametrize('val', (
                         datetime2(1, 2, 3, 23, 3, 59),
                         datetime2(2024, 3, 24, 0, 0, 1)))
def test_datetime2(val):
    res = quote_simple_value(val)
    assert res == f"'{val.year:04}-{val.month:02d}-{val.day:02d}" \
                  f" {val.hour:02d}:{val.minute:02d}:{val.second:02d}" \
                  f".{val.microsecond:06}'".encode()

@pytest.mark.parametrize('val', (
                         datetime.datetime(1, 2, 3, 23, 3, 59,
                                           tzinfo=datetime.timezone.utc),
                         datetime.datetime(2024, 3, 24, 0, 0, 1,
                                           tzinfo=datetime.timezone.utc)))
def test_datetime_utc(val):
    res = quote_simple_value(val)
    assert res == f"'{val.year:04}-{val.month:02d}-{val.day:02d}" \
                  f" {val.hour:02d}:{val.minute:02d}:{val.second:02d}" \
                  f".{(val.microsecond // 1000):03d}'".encode()


@pytest.mark.parametrize('val', (
                         datetime.datetime(1, 2, 3, 23, 3, 59,
                                           tzinfo=datetime.timezone(
                                               datetime.timedelta(hours=3))),
                         datetime.datetime(2024, 3, 24, 0, 0, 1,
                                           tzinfo=datetime.timezone(
                                               datetime.timedelta(hours=3)))))
def test_datetime_tz(val):
    res = quote_simple_value(val)
    assert res == f"'{val.year:04}-{val.month:02d}-{val.day:02d}" \
                  f" {val.hour:02d}:{val.minute:02d}:{val.second:02d}" \
                  f".{val.microsecond:06}{val.strftime('%Z')[3:]}'".encode()


def _zone(name):
    zoneinfo = pytest.importorskip('zoneinfo')
    try:
        return zoneinfo.ZoneInfo(name)
    except zoneinfo.ZoneInfoNotFoundError:
        pytest.skip(f'time zone {name} is not available (install tzdata)')


@pytest.mark.parametrize('zone, expected', (
                         ('Europe/Paris', '+02:00'),        # %Z is 'CEST'
                         ('America/Sao_Paulo', '-03:00'),   # %Z is '-03'
                         ('Asia/Kolkata', '+05:30'),        # %Z is 'IST'
                         ('America/St_Johns', '-02:30'),    # %Z is 'NDT'
                         ('UTC', ''),
                         ))
def test_datetime_zoneinfo(zone, expected):
    val = datetime.datetime(2024, 6, 15, 13, 45, 1, 123456, tzinfo=_zone(zone))
    res = quote_simple_value(val)
    fraction = '123456' if expected else '123'
    assert res == f"'2024-06-15 13:45:01.{fraction}{expected}'".encode()


@pytest.mark.parametrize('offset, expected', (
                         (datetime.timedelta(hours=-3, minutes=-30), '-03:30'),
                         (datetime.timedelta(hours=14), '+14:00'),
                         (datetime.timedelta(minutes=-1), '-00:01'),
                         ))
def test_datetime_fixed_offset(offset, expected):
    val = datetime.datetime(2024, 6, 15, 13, 45, 1,
                            tzinfo=datetime.timezone(offset))
    res = quote_simple_value(val)
    assert res == f"'2024-06-15 13:45:01.000000{expected}'".encode()


def test_datetime_offset_with_seconds():
    tz = datetime.timezone(datetime.timedelta(minutes=9, seconds=21))
    val = datetime.datetime(2024, 6, 15, 13, 45, 1, tzinfo=tz)
    with pytest.raises(ValueError):
        quote_simple_value(val)


@pytest.mark.parametrize('value, literal, literal2', [
    (datetime.datetime(1, 1, 1), b"'0001-01-01 00:00:00.000'", b"'0001-01-01 00:00:00.000000'"),
    (datetime.datetime(999, 12, 31, 23, 59, 59, 999999),
     b"'0999-12-31 23:59:59.999'", b"'0999-12-31 23:59:59.999999'"),
    (datetime.datetime(2024, 2, 29, 1, 2, 3, 4005),
     b"'2024-02-29 01:02:03.004'", b"'2024-02-29 01:02:03.004005'"),
    (datetime.date(1, 2, 3), b"'0001-02-03'", b"'0001-02-03'"),
    (datetime.time(1, 2, 3, 45), b"'01:02:03.000045'", b"'01:02:03.000045'"),
])
@pytest.mark.parametrize('charset', ['UTF-8', 'CP1252'])
def test_temporal_digits(value, literal, literal2, charset):
    """All parts have leading zeros, and microseconds are cut and not rounded."""
    assert quote_simple_value(value, False, charset) == literal
    assert quote_simple_value(value, True, charset) == literal2


@pytest.mark.parametrize('base, args', [
    (datetime.datetime, (2024, 1, 2, 3, 4, 5, 6000)),
    (datetime.date, (2024, 1, 2)),
])
def test_temporal_subclass_is_the_same(base, args):
    class Subclass(base):
        pass

    assert quote_simple_value(Subclass(*args)) == quote_simple_value(base(*args))


@pytest.mark.parametrize('charset', ['UTF-8', 'utf8', 'utf-8'])
def test_str_charset_names(charset):
    assert quote_simple_value("it's \u65e5\U0001f600", False, charset) == \
        "N'it''s \u65e5\U0001f600'".encode('utf-8')
