from __future__ import annotations

from sqlalchemy import Boolean, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.orm import Base


class AuthorityRecord(Base):
    __tablename__ = "at_authority"

    auth_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    auth_name: Mapped[str] = mapped_column(String(160), nullable=False)
    auth_scope: Mapped[str] = mapped_column(String(32), nullable=False)
    scope_json: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False)
