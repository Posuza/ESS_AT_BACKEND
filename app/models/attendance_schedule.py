from __future__ import annotations

from datetime import date, datetime, time

from sqlalchemy import Boolean, JSON, FetchedValue, UniqueConstraint, CheckConstraint, Computed, Date, DateTime, Integer, String, Time, text
from sqlalchemy.orm import Mapped, mapped_column, synonym

from app.core.orm import Base


class AttendanceSchedule(Base):
    __tablename__ = "at_schedule"
    __table_args__ = {"implicit_returning": False}

    schedule_code: Mapped[str] = mapped_column(String(80), primary_key=True, nullable=False)
    schedule_id = synonym("schedule_code")
    schedule_name: Mapped[str] = mapped_column(String(100), nullable=False)
    period_type: Mapped[str] = mapped_column(String(10), nullable=False, server_default=text("'WEEK'"))
    period_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    design_type: Mapped[str] = mapped_column(String(10), nullable=False, server_default=text("'FIXED'"))
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    repeat_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("1"))
    repeat_type: Mapped[str | None] = mapped_column(String(10), server_default=text("'WEEKLY'"))
    repeat_interval: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    lifecycle_status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'PUBLISHED'"))
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("1"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    created_by: Mapped[str] = mapped_column(String(6), nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(6))

    roster_managed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("0"))
    operational: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("0"))
    source_schedule_template_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    source_design_id = synonym("source_schedule_template_code")
    source_design_version: Mapped[int | None] = mapped_column(Integer)
    target_scope: Mapped[str | None] = mapped_column(String(12))
    target_id: Mapped[str | None] = mapped_column(String(20))
    checkin_location_type: Mapped[str | None] = mapped_column(String(12))
    checkin_location_id: Mapped[int | None] = mapped_column(Integer)
    checkout_location_type: Mapped[str | None] = mapped_column(String(12))
    checkout_location_id: Mapped[int | None] = mapped_column(Integer)

class AttendanceScheduleItem(Base):
    __tablename__ = "at_schedule_item"

    schedule_item_code: Mapped[str] = mapped_column(String(80), primary_key=True, nullable=False)
    schedule_item_id = synonym("schedule_item_code")
    schedule_code: Mapped[str] = mapped_column(String(80), nullable=False)
    schedule_id = synonym("schedule_code")
    sequence_no: Mapped[int] = mapped_column(Integer, nullable=False)
    match_type: Mapped[str] = mapped_column(String(12), nullable=False)
    specific_date: Mapped[date | None] = mapped_column(Date)
    cycle_week: Mapped[int | None] = mapped_column(Integer)
    shift_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    shift_id = synonym("shift_code")
    weekday: Mapped[int | None] = mapped_column(Integer)
    day_name: Mapped[str | None] = mapped_column(
        String(9),
        Computed(
            "CASE weekday WHEN 1 THEN 'Monday' WHEN 2 THEN 'Tuesday' "
            "WHEN 3 THEN 'Wednesday' WHEN 4 THEN 'Thursday' WHEN 5 THEN 'Friday' "
            "WHEN 6 THEN 'Saturday' WHEN 7 THEN 'Sunday' END",
            persisted=True,
        ),
    )
    day_type: Mapped[str] = mapped_column(String(10), nullable=False)
    work_mode: Mapped[str | None] = mapped_column(String(10))
    planned_start_time: Mapped[time | None] = mapped_column(Time)
    planned_end_time: Mapped[time | None] = mapped_column(Time)
    reason: Mapped[str | None] = mapped_column(String(255))
    shift_sequence: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    item_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    previous_schedule_item_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    supersedes_item_id = synonym("previous_schedule_item_code")
    lifecycle_status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'PUBLISHED'"))
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))

    employee_code: Mapped[str | None] = mapped_column(String(6))
    checkin_location_type: Mapped[str | None] = mapped_column(String(12))
    checkin_location_id: Mapped[int | None] = mapped_column(Integer)
    checkout_location_type: Mapped[str | None] = mapped_column(String(12))
    checkout_location_id: Mapped[int | None] = mapped_column(Integer)

    __table_args__ = (
        CheckConstraint("weekday IS NULL OR weekday BETWEEN 1 AND 7", name="ck_at_schedule_item_weekday"),
        CheckConstraint("match_type IN ('DATE','WEEKDAY','CYCLE_DAY')", name="ck_at_schedule_item_match_type"),
        CheckConstraint("(day_type = 'WORK' AND shift_code IS NOT NULL AND work_mode IN ('ONSITE', 'WFH')) OR (day_type IN ('OFF', 'HOLIDAY') AND shift_code IS NULL AND work_mode IS NULL)", name="ck_at_schedule_item_type"),
    )


class ScheduleDesign(Base):
    __tablename__ = "at_schedule_template"
    __table_args__ = {"implicit_returning": False}
    schedule_template_code: Mapped[str] = mapped_column(String(80), primary_key=True, nullable=False)
    design_id = synonym("schedule_template_code")
    schedule_template_name: Mapped[str] = mapped_column(String(100), nullable=False)
    design_name = synonym("schedule_template_name")
    settings: Mapped[dict] = mapped_column(JSON, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("1"))
    created_by: Mapped[str] = mapped_column(String(6), nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(6))
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    source_schedule_code: Mapped[str | None] = mapped_column(String(80), nullable=True, unique=True)
    legacy_schedule_id = synonym("source_schedule_code")

    design_code = synonym("schedule_template_code")


class ScheduleDesignItem(Base):
    __tablename__ = "at_schedule_template_item"
    schedule_template_item_code: Mapped[str] = mapped_column(String(80), primary_key=True, nullable=False)
    design_item_id = synonym("schedule_template_item_code")
    schedule_template_code: Mapped[str] = mapped_column(String(80), nullable=False)
    design_id = synonym("schedule_template_code")
    sequence_no: Mapped[int] = mapped_column(Integer, nullable=False)
    rule: Mapped[dict] = mapped_column(JSON, nullable=False)
    __table_args__ = (UniqueConstraint("schedule_template_code", "sequence_no"), {"implicit_returning": False})
