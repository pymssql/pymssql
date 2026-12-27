# -*- coding: utf-8 -*-
"""
Basic SQLAlchemy tests.
"""

import unittest
from decimal import Decimal

import pytest

from .helpers import config, eq_

try:
    import sqlalchemy as sa
except ImportError:
    pytest.skip('SQLAlchemy is not available', allow_module_level=True)
from sqlalchemy.orm import sessionmaker, declarative_base
from sqlalchemy.orm.exc import StaleDataError

engine = sa.create_engine(
        'mssql+pymssql://%s:%s@%s:%s/%s' % (
            config.user,
            config.password,
            config.server,
            config.port,
            config.database
        ),
        echo=False
    )

meta = sa.MetaData()
Base = declarative_base(metadata=meta)
Session = sessionmaker(bind=engine)

#sess = Session()

class SAObj(Base):
    __tablename__ = 'sa_test_objs'
    __allow_unmapped__ = True
    id = sa.Column(sa.Integer, primary_key=True)
    name = sa.Column(sa.String(50))
    data = sa.Column(sa.PickleType)

#saotbl = SAObj.__table__
#
#saotbl.drop(engine, checkfirst=True)
#saotbl.create(engine)

@pytest.mark.mssql_server_required
class TestSA(unittest.TestCase):

    def setUp(self):
        self.sess = Session()
        self.saotbl = SAObj.__table__
        self.saotbl.drop(engine, checkfirst=True)
        self.saotbl.create(engine)

    def tearDown(self):
        # issue rollback first, otherwise clearing the table might give us
        # an error that the session is in a bad state
        self.sess.rollback()
        self.sess.execute(SAObj.__table__.delete())
        self.sess.commit()

    def test_basic_usage(self):
        s = SAObj(name='foobar')
        self.sess.add(s)
        self.sess.commit()
        assert s.id
        assert self.sess.query(SAObj).count() == 1

    def test_pickle_type(self):
        s = SAObj(name='foobar', data=['one'])
        self.sess.add(s)
        self.sess.commit()
        res = self.sess.execute(sa.select(self.saotbl.c.data))
        row = res.fetchone()
        eq_(row[0], ['one'])


# --- server_side_params=True ----------------------------------------------------------

class Versioned(Base):
    __tablename__ = 'sa_test_versioned'
    id = sa.Column(sa.Integer, primary_key=True)
    name = sa.Column(sa.String(50))
    price = sa.Column(sa.Numeric(10, 2))
    version = sa.Column(sa.Integer, nullable=False)
    __mapper_args__ = {'version_id_col': version}


@pytest.fixture
def params_engine():
    """An engine whose queries send their parameters through sp_executesql."""
    created = sa.create_engine(engine.url, connect_args={'server_side_params': True})
    with created.connect() as connection:
        assert connection.scalar(sa.text('SELECT @@NESTLEVEL WHERE 1 = :one'), {'one': 1}) > 0
    yield created
    created.dispose()


@pytest.fixture
def params_session(params_engine):
    Versioned.__table__.drop(params_engine, checkfirst=True)
    Versioned.__table__.create(params_engine)
    with sessionmaker(bind=params_engine)() as session:
        yield session
    Versioned.__table__.drop(params_engine)


@pytest.mark.mssql_server_required
def test_params_insert_and_update(params_session):
    """The version counter needs the right rowcount."""
    obj = Versioned(name="it's", price=Decimal('1.50'))
    params_session.add(obj)
    params_session.commit()
    assert obj.id == 1

    obj.name = 'other'
    params_session.commit()
    assert (obj.name, obj.price, obj.version) == ('other', Decimal('1.50'), 2)

    params_session.execute(sa.text('UPDATE sa_test_versioned SET version = 9'))
    obj.name = 'stale'
    with pytest.raises(StaleDataError):
        params_session.flush()
    params_session.rollback()


@pytest.mark.mssql_server_required
def test_params_many_objects_and_in(params_session):
    objects = [Versioned(name=f'name {n}') for n in range(50)]
    params_session.add_all(objects)
    params_session.commit()
    assert sorted(obj.id for obj in objects) == list(range(1, 51))
    # Every object got the id of its own row.
    rows = params_session.execute(sa.select(Versioned.id, Versioned.name)).all()
    assert {obj.id: obj.name for obj in objects} == dict(map(tuple, rows))

    query = sa.select(sa.func.count()).where(Versioned.id.in_([1, 5, 50, 51]))
    assert params_session.scalar(query) == 3


@pytest.mark.mssql_server_required
def test_params_repeated_expression(params_session):
    params_session.add_all([Versioned(name=None), Versioned(name=None)])
    params_session.commit()

    name = sa.func.coalesce(Versioned.name, 'x')
    query = sa.select(name, sa.func.count()).group_by(name)
    assert params_session.execute(query).all() == [('x', 2)]

    # Equal but separate expressions get separate parameters.
    query = sa.select(sa.func.coalesce(Versioned.name, 'x')).group_by(
        sa.func.coalesce(Versioned.name, 'x'))
    with pytest.raises(sa.exc.DBAPIError) as excinfo:
        params_session.execute(query)
    assert excinfo.value.orig.number == 8120
    params_session.rollback()


@pytest.mark.mssql_server_required
@pytest.mark.skipif(sa.__version__.split('.')[:2] == ['2', '0'],
                    reason='scope_identity_must_be_embedded is not used before 2.1')
def test_params_without_implicit_returning(params_engine):
    """SELECT scope_identity() in a query of its own does not see the INSERT."""
    params_engine.dialect.scope_identity_must_be_embedded = True
    table = sa.Table('sa_test_plain', sa.MetaData(),
                     sa.Column('id', sa.Integer, primary_key=True),
                     sa.Column('v', sa.Integer), implicit_returning=False)
    table.drop(params_engine, checkfirst=True)
    table.create(params_engine)
    try:
        with params_engine.begin() as connection:
            for expected in (1, 2):
                result = connection.execute(table.insert().values(v=5))
                assert tuple(result.inserted_primary_key) == (expected,)
    finally:
        table.drop(params_engine)
