from __future__ import annotations

from datetime import date

from sqlalchemy import BigInteger, Date, Integer, String, Text, DateTime, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.orm import Base


class PolicyAssignmentRecord(Base):
    __tablename__ = "at_policy_assignments"

    assignment_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    auth_id: Mapped[str] = mapped_column(String(32), nullable=False)
    policy_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    subject_type: Mapped[str] = mapped_column(String(32), nullable=False)
    subject_id: Mapped[str] = mapped_column(String(64), nullable=False)
    overrides_json: Mapped[str] = mapped_column(Text, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    assigned_by: Mapped[str] = mapped_column(String(64), nullable=False)
    approved_by: Mapped[str | None] = mapped_column(String(64))

    created_at = mapped_column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    updated_at = mapped_column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
