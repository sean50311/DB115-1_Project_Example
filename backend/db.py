"""PostgreSQL access: a connection pool + one transaction per request.

In the 113-1 version all client threads shared ONE connection and ONE
cursor, so one client's commit/rollback also committed/rolled back the
other clients' work. Here every `with transaction()` block borrows its own
connection from the pool, so each request is an independent transaction.
"""
from contextlib import contextmanager

import psycopg2
import psycopg2.extras
from psycopg2.pool import ThreadedConnectionPool

from config import PG

_pool = None


def init_pool(minconn=2, maxconn=30):
    global _pool
    _pool = ThreadedConnectionPool(minconn, maxconn, **PG)


def close_pool():
    if _pool is not None:
        _pool.closeall()


@contextmanager
def transaction():
    """Run the block as one transaction.

    COMMIT if the block finishes normally, ROLLBACK if it raises.
    Rows come back as dicts (column name -> value).
    """
    conn = _pool.getconn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        _pool.putconn(conn)


def query_all(sql, params=None):
    with transaction() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def query_one(sql, params=None):
    with transaction() as cur:
        cur.execute(sql, params)
        return cur.fetchone()
