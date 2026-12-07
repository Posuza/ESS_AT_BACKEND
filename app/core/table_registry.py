"""Shared reflected SQLAlchemy tables, isolated by engine and schema."""
from threading import RLock
from weakref import WeakKeyDictionary
from sqlalchemy import MetaData, Table

_registry = WeakKeyDictionary()
_lock = RLock()

def get_table(session, name):
    connection = session.connection()
    engine = connection.engine
    with _lock:
        metadata = _registry.get(engine)
        if metadata is None:
            metadata = MetaData()
            _registry[engine] = metadata
        if name not in metadata.tables:
            # Reflection failure must not leave a partially initialized table cached.
            try:
                Table(name, metadata, autoload_with=connection, resolve_fks=False)
            except Exception:
                if name in metadata.tables:
                    metadata.remove(metadata.tables[name])
                raise
        return metadata.tables[name]

def clear_table_registry(engine):
    """Call after schema migrations, never during normal requests."""
    with _lock:
        _registry.pop(engine, None)
