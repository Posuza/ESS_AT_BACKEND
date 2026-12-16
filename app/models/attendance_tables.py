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

emp_shift_log = Table(
    "at_emp_shift_log", md,
    Column("emp_shift_log_code", BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True),
    code("emp_shift_code", nullable=False),
    code("action", 64, nullable=False),
    Column("before_data", payload()), Column("after_data", payload()),
    Column("change_reason", Text), code("changed_by", 6), now("changed_at"),
    Index("ix_emp_shift_log_shift", "emp_shift_code", "changed_at", "emp_shift_log_code"),
)

from app.models.location_redesign import regular, unassigned

location_assignment = regular.to_metadata(md)
unassigned_location = unassigned.to_metadata(md)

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

location_assignment_log = Table(
    "at_location_assignment_log", md,
    Column("log_code", BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True),
    code("employee_code", 6, nullable=False),
    code("entity_code", nullable=False),
    code("entity_type", 32, nullable=False),
    code("action", 64, nullable=False),
    Column("before_data", payload()), Column("after_data", payload()),
    code("changed_by", 6, nullable=False), dt("changed_at", nullable=False),
    Index("ix_location_history_employee", "employee_code", "changed_at", "log_code"),
    Index("ix_location_history_employee_cursor", "employee_code", "log_code"),
    Index("ix_location_history_entity", "entity_type", "entity_code", "changed_at", "log_code"),
)
