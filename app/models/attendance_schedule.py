from __future__ import annotations

from datetime import date, datetime, time

from sqlalchemy import Boolean, JSON, ForeignKey, UniqueConstraint, CheckConstraint, Computed, Date, DateTime, Integer, String, Time, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.orm import Base


class AttendanceSchedule(Base):
    __tablename__ = "at_schedule"

    schedule_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    schedule_code: Mapped[str] = mapped_column(String(30), nullable=False, unique=True)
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

    operational: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("0"))
    source_design_id: Mapped[int | None] = mapped_column(Integer)
    source_design_version: Mapped[int | None] = mapped_column(Integer)
    target_scope: Mapped[str | None] = mapped_column(String(12))
    target_id: Mapped[str | None] = mapped_column(String(20))
    checkin_location_type: Mapped[str | None] = mapped_column(String(12))
    checkin_location_id: Mapped[int | None] = mapped_column(Integer)
    checkout_location_type: Mapped[str | None] = mapped_column(String(12))
    checkout_location_id: Mapped[int | None] = mapped_column(Integer)

class AttendanceScheduleItem(Base):
    __tablename__ = "at_schedule_item"

    schedule_item_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    schedule_id: Mapped[int] = mapped_column(Integer, nullable=False)
    sequence_no: Mapped[int] = mapped_column(Integer, nullable=False)
    match_type: Mapped[str] = mapped_column(String(12), nullable=False)
    specific_date: Mapped[date | None] = mapped_column(Date)
    cycle_week: Mapped[int | None] = mapped_column(Integer)
    shift_id: Mapped[int | None] = mapped_column(Integer)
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
    item_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    supersedes_item_id: Mapped[int | None] = mapped_column(Integer)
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
        CheckConstraint("(day_type = 'WORK' AND shift_id IS NOT NULL AND work_mode IN ('ONSITE', 'WFH')) OR (day_type IN ('OFF', 'HOLIDAY') AND shift_id IS NULL AND work_mode IS NULL)", name="ck_at_schedule_item_type"),
    )


class AttendanceScheduleOverride(Base):
    __tablename__ = "at_schedule_override"

    override_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    schedule_assign_id: Mapped[int] = mapped_column(Integer, nullable=False)
    work_date: Mapped[date] = mapped_column(Date, nullable=False)
    target_scope: Mapped[str] = mapped_column(String(12), nullable=False)
    target_id: Mapped[str] = mapped_column(String(20), nullable=False)
    day_type: Mapped[str] = mapped_column(String(10), nullable=False)
    shift_id: Mapped[int | None] = mapped_column(Integer)
    work_mode: Mapped[str | None] = mapped_column(String(10))
    planned_start_time: Mapped[time | None] = mapped_column(Time)
    planned_end_time: Mapped[time | None] = mapped_column(Time)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    reason: Mapped[str] = mapped_column(String(255), nullable=False)
    approval_status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'DRAFT'"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("1"))
    requested_by: Mapped[str] = mapped_column(String(6), nullable=False)
    requested_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    approved_by: Mapped[str | None] = mapped_column(String(6))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))


class AttendanceScheduleAssignment(Base):
    __tablename__ = "at_schedule_assignment"

    schedule_assign_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    target_scope: Mapped[str] = mapped_column(String(12), nullable=False)
    target_id: Mapped[str] = mapped_column(String(20), nullable=False)
    schedule_id: Mapped[int] = mapped_column(Integer, nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date)
    checkin_location_type: Mapped[str] = mapped_column(String(12), nullable=False)
    checkin_location_id: Mapped[int | None] = mapped_column(Integer)
    checkout_location_type: Mapped[str] = mapped_column(String(12), nullable=False)
    checkout_location_id: Mapped[int | None] = mapped_column(Integer)
    reason: Mapped[str | None] = mapped_column(String(255))
    priority: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    lifecycle_status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'PUBLISHED'"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    created_by: Mapped[str] = mapped_column(String(6), nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(6))

    __table_args__ = (
        CheckConstraint("effective_to IS NULL OR effective_to >= effective_from", name="ck_at_schedule_assignment_dates"),
        CheckConstraint("target_scope IN ('FIELD','DEPARTMENT','DIVISION','SECTOR','ZONE','ROUTE','EMPLOYEE')", name="ck_at_schedule_assignment_scope"),
        CheckConstraint("(checkin_location_type IS NULL OR checkin_location_type IN ('REGISTERED','UNREGISTERED')) AND (checkout_location_type IS NULL OR checkout_location_type IN ('REGISTERED','UNREGISTERED'))", name="ck_at_schedule_assignment_location_types"),
        CheckConstraint("(checkin_location_type != 'UNREGISTERED' OR checkin_location_id IS NULL) AND (checkout_location_type != 'UNREGISTERED' OR checkout_location_id IS NULL)", name="ck_at_schedule_assignment_unregistered_locations"),
    )


class ScheduleDesign(Base):
    __tablename__ = "at_schedule_design"
    design_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    design_code: Mapped[str] = mapped_column(String(30), nullable=False, unique=True)
    design_name: Mapped[str] = mapped_column(String(100), nullable=False)
    settings: Mapped[dict] = mapped_column(JSON, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("1"))
    created_by: Mapped[str] = mapped_column(String(6), nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(6))
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    legacy_schedule_id: Mapped[int | None] = mapped_column(Integer, unique=True)


class ScheduleDesignItem(Base):
    __tablename__ = "at_schedule_design_item"
    design_item_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    design_id: Mapped[int] = mapped_column(ForeignKey("at_schedule_design.design_id"), nullable=False)
    sequence_no: Mapped[int] = mapped_column(Integer, nullable=False)
    rule: Mapped[dict] = mapped_column(JSON, nullable=False)
    __table_args__ = (UniqueConstraint("design_id", "sequence_no"),)
