import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import TimeoutError
from sqlalchemy.pool import QueuePool


def test_pool_exhaustion_and_recovery(tmp_path):
    engine = create_engine(
        "sqlite:///" + (tmp_path / "pool.db").as_posix(),
        poolclass=QueuePool, pool_size=1, max_overflow=0, pool_timeout=0.1,
    )
    try:
        with engine.connect():
            with pytest.raises(TimeoutError):
                engine.connect()
        assert engine.pool.checkedout() == 0
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT 1")) == 1
        assert engine.pool.checkedout() == 0
    finally:
        engine.dispose()


def test_failed_transaction_releases_connection(tmp_path):
    engine = create_engine(
        "sqlite:///" + (tmp_path / "rollback.db").as_posix(),
        poolclass=QueuePool, pool_size=1, max_overflow=0,
    )
    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE records (id INTEGER)"))
        with pytest.raises(RuntimeError):
            with engine.begin() as conn:
                conn.execute(text("INSERT INTO records VALUES (1)"))
                raise RuntimeError("simulated transaction failure")
        assert engine.pool.checkedout() == 0
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT COUNT(*) FROM records")) == 0
    finally:
        engine.dispose()
