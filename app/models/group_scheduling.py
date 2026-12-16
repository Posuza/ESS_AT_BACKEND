"""Canonical group scheduling tables. Code keys; no physical foreign keys."""
from sqlalchemy import Column, Table, String, Text, Integer, Date, DateTime, Time, Index, UniqueConstraint, text
from app.core.orm import Base

md = Base.metadata

def code(name, primary=False, nullable=False):
    return Column(name, String(80), primary_key=primary, nullable=nullable and not primary)

def flag(name, default):
    return Column(name, Integer, nullable=False, server_default=text(str(default)))

def audit():
    return (
        code("created_by"),
        Column("created_at", DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
        code("updated_by", nullable=True),
        Column("updated_at", DateTime),
    )

employee_group = Table(
    "at_employee_group", md,
    code("employee_group_code", primary=True),
    Column("employee_group_name", String(255), nullable=False),
    flag("is_active", 1),
    *audit(),
)

group_shift = Table(
    "at_group_shift", md,
    code("group_shift_code", primary=True),
    Column("version", String(20), nullable=False),
    Column("work_period", String(20), nullable=False),
    Column("duration_type", Integer, nullable=False),
    Column("shift_name", String(255), nullable=False),
    Column("plan_check_in", Time, nullable=False),
    Column("plan_check_out", Time, nullable=False),
    Column("ot_type", String(20), nullable=False, server_default=text("'NONE'")),
    Column("ot_duration", Integer),
    Column("effective_at", DateTime, nullable=False),
    flag("is_used", 0),
    Column("terminated_at", DateTime),
    flag("is_active", 1),
    *audit(),
)

calendar_item = Table(
    "at_calendar_item", md,
    code("calendar_item_code", primary=True),
    Column("work_date", Date, nullable=False),
    code("employee_group_code"),
    Column("day_type", String(24), nullable=False),
    code("group_shift_code", nullable=True),
    Column("remark", Text),
    UniqueConstraint("employee_group_code", "work_date", name="uq_calendar_group_date"),
)

employee_group_assignment = Table(
    "at_employee_group_assignment", md,
    code("assignment_code", primary=True),
    code("employee_code"),
    Column("version", String(20), nullable=False),
    code("employee_group_code"),
    Column("effective_at", DateTime, nullable=False),
    Column("terminated_at", DateTime),
    flag("is_used", 0),
    flag("is_active", 1),
    *audit(),
    Index("ix_group_assignment_employee_effective", "employee_code", "effective_at"),
)

emp_shift_adjustment = Table(
    "at_emp_shift_adjustment", md,
    code("adjustment_code", primary=True),
    code("assignment_code"),
    Column("adjustment_type", String(24), nullable=False),
    code("from_calendar_item_code"),
    Column("from_start_at", DateTime),
    Column("from_end_at", DateTime),
    code("to_calendar_item_code", nullable=True),
    Column("to_start_at", DateTime),
    Column("to_end_at", DateTime),
    Column("ot_mode", String(20)),
    Column("ot_duration", Integer),
    flag("is_used", 0),
    Column("reason", Text),
    *audit(),
    Index("ix_adjustment_assignment_source", "assignment_code", "from_calendar_item_code"),
    Index("ix_adjustment_assignment_target", "assignment_code", "to_calendar_item_code"),
)
