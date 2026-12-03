"""Append-only readiness submissions for each employee and work date."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Date, DateTime, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, synonym
from app.core.orm import Base


class WorkReadiness(Base):
    __tablename__ = "at_work_readiness"
    __table_args__ = (Index("ix_at_work_readiness_employee_date_id", "employee_code", "work_date", "readiness_code"),)

    day_item_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    schedule_session_id = synonym("day_item_code")
    readiness_code: Mapped[str] = mapped_column(String(80), primary_key=True, nullable=False)
    readiness_id = synonym("readiness_code")
    employee_code: Mapped[str] = mapped_column(String(20), nullable=False)
    work_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    created_by: Mapped[str] = mapped_column(String(20), nullable=False)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    day_item_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
