from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, synonym

from app.core.constants import DBConstants
from app.core.orm import Base


class CheckpointAssignment(Base):
    __tablename__ = "at_assignment"

    __table_args__ = (
        UniqueConstraint(
            "work_date",
            "schedule_item_code",
            "parent_assignment_key",
            "active_unique_key",
            name="uq_cp_assign_work_item_parent",
        ),
        Index(
            "ix_cp_assign_work_date",
            "work_date",
        ),
        Index(
            "ix_checkpoint_assignment_reserved_by",
            "reserved_by",
        ),
    )

    assignment_code: Mapped[str] = mapped_column(String(80), primary_key=True, nullable=False)
    assignment_id = synonym("assignment_code")

    work_date: Mapped[date] = mapped_column(
        Date,
        nullable=False,
    )

    schedule_item_code: Mapped[str] = mapped_column(String(80), nullable=False)
    schedule_item_id = synonym("schedule_item_code")

    # ============================================================
    # Schedule Rule Engine
    # ============================================================
    # คอลัมน์ชุดนี้ถูกสร้างและจัดการโดยระบบ Schedule Rule ของทีม
    # ESS ใช้สำหรับอ่านที่มาของ Assignment และระบุรอบตรวจ

    schedule_rule_set_id: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    schedule_rule_id: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    # ใช้ระบุรอบตรวจที่ Assignment ถูกสร้างขึ้นมา
    # Assignment หลายวันในรอบเดียวกันสามารถมี schedule_rule_run_id เดียวกัน
    schedule_rule_run_id: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    # Run ที่ Rule Engine ใช้สำหรับปิด Assignment
    # ESS ใช้อ่านข้อมูลเท่านั้น
    schedule_rule_closed_run_id: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    schedule_rule_source: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True,
    )

    # ใช้เชื่อมงานสายตรวจกับหลักฐานการลงเวลาใน time_record
    # งานที่ยังไม่ได้เช็คอิน หรือเป็นงานที่ไม่ได้ผูก time_record จะเป็น NULL
    time_record_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    time_record_id = synonym("time_record_code")

    parent_assignment_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    parent_assignment_id = synonym("parent_assignment_code")

    parent_assignment_key: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
        index=True,
    )

    active_unique_key: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
        index=True,
    )

    recheck_depth: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    due_datetime: Mapped[datetime | None] = mapped_column(
        DateTime,
        nullable=True,
    )

    assignment_status: Mapped[str] = mapped_column(
        Enum(
            "pending",
            "in_progress",
            "completed",
            "cancelled",
            "repaired",
            name="checkpoint_assignment_status_enum",
            native_enum=False,
            validate_strings=True,
            length=DBConstants.CHECKPOINT_ASSIGNMENT_STATUS_LENGTH,
        ),
        nullable=False,
        default="pending",
        server_default=text("'pending'"),
    )

    started_at: Mapped[datetime | None] = mapped_column(
        DateTime,
        nullable=True,
    )

    started_by: Mapped[str | None] = mapped_column(
        String(DBConstants.EMPLOYEE_CODE_LENGTH),
        nullable=True,
    )

    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime,
        nullable=True,
    )

    completed_by: Mapped[str | None] = mapped_column(
        String(DBConstants.EMPLOYEE_CODE_LENGTH),
        nullable=True,
    )

    recheck_reason: Mapped[str | None] = mapped_column(
        String(DBConstants.REMARK_LENGTH),
        nullable=True,
    )

    # ผู้ที่จองหน่วยงานไว้ขณะอยู่นอกพื้นที่
    # ต้องแยกจาก started_by เพราะ started_by คือผู้ที่เช็กอินเข้าตรวจจริงแล้ว
    reserved_by: Mapped[str | None] = mapped_column(
        String(DBConstants.EMPLOYEE_CODE_LENGTH),
        nullable=True,
    )

    # วันที่และเวลาที่กดยืนยันการจอง
    reserved_at: Mapped[datetime | None] = mapped_column(
        DateTime,
        nullable=True,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("1"),
    )

    mark_flag: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("0"),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP"),
    )

    created_by: Mapped[str] = mapped_column(
        String(DBConstants.EMPLOYEE_CODE_LENGTH),
        nullable=False,
    )

    updated_by: Mapped[str | None] = mapped_column(
        String(DBConstants.EMPLOYEE_CODE_LENGTH),
        nullable=True,
    )
