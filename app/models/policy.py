from __future__ import annotations

from sqlalchemy import BigInteger, Integer, String, Text, DateTime, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.orm import Base


class PolicyRecord(Base):
    __tablename__ = "at_policies"

    policy_id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    policy_code: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    policy_name: Mapped[str] = mapped_column(String(180), nullable=False)
    policy_level: Mapped[str] = mapped_column(String(40), nullable=False)
    policy_category: Mapped[str] = mapped_column(String(80), nullable=False)
    parent_policy_id: Mapped[int | None] = mapped_column(BigInteger)
    rules_json: Mapped[str] = mapped_column(Text, nullable=False)
    protected_rules_json: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)

    created_at = mapped_column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    updated_at = mapped_column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
