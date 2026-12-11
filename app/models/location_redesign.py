"""Target location schema for the coordinated migration.

Deliberately isolated from Base.metadata until the existing database is migrated.
Never call create_all against an existing production database as a migration.
"""
from sqlalchemy import (
    MetaData, Table, Column, String, Text, Integer, DateTime,
    CheckConstraint, UniqueConstraint, Index, text,
)

metadata = MetaData()

def identity_fields():
    return [
        Column("is_active", Integer, nullable=False, server_default=text("1")),
        Column("created_by", String(6), nullable=False),
        Column("created_at", DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
        Column("updated_by", String(6)),
        Column("updated_at", DateTime),
    ]

regular = Table(
    "at_location_assignment", metadata,
    Column("assignment_code", String(80), primary_key=True),
    Column("employee_code", String(6), nullable=False),
    Column("location_code", String(32), nullable=False),
    *identity_fields(),
    UniqueConstraint("employee_code", "location_code", name="uq_employee_location"),
    CheckConstraint("is_active IN (0,1)"),
    Index("ix_location_assignment_employee", "employee_code", "is_active"),
)

unassigned = Table(
    "at_unassigned_location", metadata,
    Column("unassigned_location_code", String(80), primary_key=True),
    Column("employee_code", String(6), nullable=False),
    Column("effective_from", DateTime, nullable=False),
    Column("effective_to", DateTime, nullable=False),
    Column("reason", Text, nullable=False),
    *identity_fields(),
    CheckConstraint("is_active IN (0,1)"),
    CheckConstraint("length(trim(reason)) > 0"),
    CheckConstraint("effective_to > effective_from", name="ck_unassigned_effective_range"),
    Index("ix_unassigned_employee_effective", "employee_code", "is_active", "effective_from", "effective_to"),
)
