from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class LegacyBase(DeclarativeBase):
    """Retired mappings; excluded from active schema initialization."""
    pass
