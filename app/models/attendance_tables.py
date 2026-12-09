"""Schema declarations for tables accessed by reflected SQLAlchemy Core services.

Keep the existing code keys and physical column names. These declarations
register DDL only; live services continue using the shared table registry.
"""
from sqlalchemy import (
    Table, Column, String, Text, Integer, BigInteger, Date, DateTime, Index,
    CheckConstraint, ForeignKey, text,
)
from sqlalchemy.dialects.mysql import LONGTEXT
from app.core.orm import Base

md = Base.metadata

def payload():
    return Text().with_variant(LONGTEXT(), "mysql")

def code(name, size=80, **kw):
    return Column(name, String(size), **kw)

def integer(name, **kw):
    return Column(name, Integer, **kw)

def dt(name, **kw):
    return Column(name, DateTime, **kw)

def now(name):
    return dt(name, nullable=False, server_default=text("CURRENT_TIMESTAMP"))

def zero(name):
    return integer(name, nullable=False, server_default=text("0"))

def flag(name, default):
    return integer(name, nullable=False, server_default=text(str(default)))

emp_shift = Table(
    "at_emp_shift", md,
    code("emp_shift_code", primary_key=True),
    code("employee_code", 6, nullable=False),
    Column("work_date", Date, nullable=False),
    code("shift_name", 100),
    code("shift_type", 10, nullable=False),
    code("work_mode", 10),
    dt("planned_start_at"), dt("planned_end_at"),
    zero("work_minutes"), zero("break_minutes"),
    dt("break_start_at"), dt("break_end_at"),
    code("overtime_mode", 12, nullable=False, server_default=text("'NONE'")),
    dt("overtime_start_at"), dt("overtime_end_at"),
    dt("checkin_open_at"), dt("checkin_close_at"),
    dt("checkout_open_at"), dt("checkout_close_at"),
    zero("grace_in_minutes"), zero("grace_out_minutes"),
    code("checkin_location_type", 64), integer("checkin_location_id"),
    code("checkin_location_name", 150),
    code("checkout_location_type", 64), integer("checkout_location_id"),
    code("checkout_location_name", 150),
    code("status", 12, nullable=False, server_default=text("'ACTIVE'")),
    code("created_by", 6, nullable=False), now("created_at"),
    code("updated_by", 6), now("updated_at"),
    dt("checkin_used_at"), dt("checkout_used_at"),
    Column("remark", Text),
    code("checkin_group_code", 64), code("checkout_group_code", 64),
    CheckConstraint("shift_type IN ('WORK','OFF','HOLIDAY','OTHER')"),
    CheckConstraint("status IN ('ACTIVE','CANCELLED')"),
    CheckConstraint("work_minutes>=0 AND break_minutes>=0 AND grace_in_minutes>=0 AND grace_out_minutes>=0"),
    CheckConstraint("(planned_start_at IS NULL AND planned_end_at IS NULL) OR (planned_start_at IS NOT NULL AND planned_end_at IS NOT NULL AND planned_end_at>planned_start_at)"),
    CheckConstraint("shift_type!='WORK' OR planned_start_at IS NOT NULL"),
    CheckConstraint("(break_start_at IS NULL AND break_end_at IS NULL) OR (break_start_at IS NOT NULL AND break_end_at IS NOT NULL AND break_end_at>break_start_at)"),
    CheckConstraint("overtime_mode IN ('NONE','FIXED','ADDITIONAL')"),
    CheckConstraint("(overtime_mode='FIXED' AND overtime_start_at IS NOT NULL AND overtime_end_at IS NOT NULL AND overtime_end_at>overtime_start_at) OR (overtime_mode!='FIXED' AND overtime_start_at IS NULL AND overtime_end_at IS NULL)"),
    CheckConstraint("checkin_open_at IS NULL OR checkin_close_at IS NULL OR checkin_close_at>=checkin_open_at"),
    CheckConstraint("checkout_open_at IS NULL OR checkout_close_at IS NULL OR checkout_close_at>=checkout_open_at"),
    Index("ix_emp_shift_employee_date", "employee_code", "work_date", "planned_start_at"),
    Index("ix_emp_shift_work_date", "work_date", "status"),
)

emp_shift_log = Table(
    "at_emp_shift_log", md,
    Column("emp_shift_log_code", BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True),
    code("emp_shift_code", nullable=False),
    code("action", 64, nullable=False),
    Column("before_data", payload()), Column("after_data", payload()),
    Column("change_reason", Text), code("changed_by", 6), now("changed_at"),
    Index("ix_emp_shift_log_shift", "emp_shift_code", "changed_at", "emp_shift_log_code"),
)

user_group = Table(
    "at_user_group", md,
    code("group_code", 64, primary_key=True),
    code("group_name", 255, nullable=False),
    code("employee_code", 6, primary_key=True),
    flag("is_active", 1), flag("is_deleted", 0),
    code("created_by", 6, nullable=False), now("created_at"),
    code("updated_by", 6), dt("updated_at"),
    CheckConstraint("length(trim(group_name))>0"),
    CheckConstraint("is_active IN (0,1) AND is_deleted IN (0,1)"),
    Index("ix_reduced_group_employee", "employee_code"),
)

location_assignment = Table(
    "at_location_assignment", md,
    code("assignment_code", 80, primary_key=True),
    code("group_code", 64, nullable=False),
    Column("location_code", String(32), ForeignKey("at_site_location.location_code"), primary_key=True),
    Column("start_date", Date, nullable=False),
    Column("end_date", Date, nullable=False),
    code("status", 32, nullable=False, server_default=text("'NORMAL'")),
    flag("is_active", 1), flag("is_deleted", 0),
    code("created_by", 6, nullable=False), now("created_at"),
    code("updated_by", 6), dt("updated_at"),
    Column("employee_snapshot", payload(), nullable=False),
    CheckConstraint("end_date>=start_date"),
    CheckConstraint("length(trim(status))>0"),
    CheckConstraint("is_active IN (0,1) AND is_deleted IN (0,1) AND NOT(is_active=1 AND is_deleted=1)"),
    CheckConstraint("json_valid(employee_snapshot) AND upper(json_type(employee_snapshot))='ARRAY'"),
    Index("ix_reduced_assignment_dates", "start_date", "end_date", "is_active", "is_deleted"),
)

location_assignment_log = Table(
    "at_location_assignment_log", md,
    Column("log_code", BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True),
    code("entity_code", nullable=False), code("action", 64, nullable=False),
    Column("before_data", payload()), Column("after_data", payload()),
    Column("reason", Text, nullable=False),
    code("changed_by", 6, nullable=False), now("changed_at"),
    CheckConstraint("length(trim(reason))>0"),
    Index("ix_ula_log", "entity_code", "changed_at"),
)

time_record_log = Table(
    "at_time_record_log", md,
    Column("time_record_log_code", BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True),
    Column("time_record_code", String(80), nullable=False),
    code("emp_shift_code", nullable=False),
    code("employee_code", 6, nullable=False),
    code("action", 16, nullable=False),
    Column("before_data", payload()), Column("after_data", payload(), nullable=False),
    Column("change_reason", Text, nullable=False),
    code("changed_by", 6, nullable=False), dt("changed_at", nullable=False),
    CheckConstraint("action IN ('CREATE','UPDATE','VOID','RESTORE')"),
    CheckConstraint("length(trim(change_reason))>=3"),
    Index("ix_time_record_log_shift", "emp_shift_code", "changed_at"),
    Index("ix_time_record_log_record", "time_record_code", "changed_at"),
)
