from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.reference_validation import install_reference_validation
from app.core.code_sequences import install_code_allocation, install_mysql_lock_release


engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    **({"isolation_level": "READ COMMITTED"} if settings.DB_DRIVER == "mysql" else {}),

    # MySQL อาจตัด connection ที่ idle นาน
    # ให้ SQLAlchemy recycle connection ก่อนถึงเวลานั้น
    pool_recycle=1800,

    # ใช้ร่วมกันระหว่าง FastAPI และ PDF Worker
    pool_size=10,
    max_overflow=10,

    future=True,
)

SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
    future=True,
)


install_mysql_lock_release(engine)
install_code_allocation(SessionLocal)
install_reference_validation(SessionLocal)

def get_db() -> Generator[Session, None, None]:
    """
    Dependency สำหรับ FastAPI endpoint
    """

    db = SessionLocal()

    try:
        yield db
    finally:
        db.close()