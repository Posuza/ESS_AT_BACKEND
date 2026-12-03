from __future__ import annotations

from typing import Any, Final
import json

from fastapi import HTTPException, status
from fastapi.encoders import jsonable_encoder
from pydantic import ValidationError
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.constants import DBConstants
from app.core.error_messages import (
    DATABASE_ERROR_DETAIL,
    DUPLICATE_SHIFT_DETAIL,
    EMPLOYEE_NOT_FOUND_DETAIL,
    INVALID_REFERENCE_DETAIL,
    SHIFT_NOT_FOUND_DETAIL,
)
from app.models.employees import Employees
from app.models.shift import Shift
from app.schemas.shift import ShiftBase, ShiftCreate, ShiftUpdate


SHIFT_BUSINESS_FIELDS: Final[tuple[str, ...]] = (
    "shift_code",
    "shift_name",
    "start_time",
    "end_time",
    "crosses_midnight",
    "break_minutes",
    "break_start_time",
    "break_end_time",
    "work_minutes",
    "grace_in_minutes",
    "grace_out_minutes",
    "checkin_open_before_minutes",
    "checkin_open_after_minutes",
    "checkout_open_before_minutes",
    "checkout_open_after_minutes",
    "overtime_mode",
    "overtime_start_time",
    "overtime_end_time",
    "is_active",
    "effective_from",
    "effective_to",
)


class ShiftService:
    @staticmethod
    def _commit_and_refresh(db: Session, instance: Shift) -> None:
        try:
            db.commit()
            db.refresh(instance)
        except IntegrityError as e:
            db.rollback()
            if "duplicate_shift_name" in str(e.orig):
                raise HTTPException(409, "ชื่อนี้มีอยู่แล้ว กรุณาใช้ชื่ออื่น") from e
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=INVALID_REFERENCE_DETAIL,
            ) from e
        except SQLAlchemyError as e:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=DATABASE_ERROR_DETAIL,
            ) from e

    @staticmethod
    def _get_employee_by_code(
        db: Session,
        employee_code: str,
    ) -> Employees | None:
        stmt = select(Employees).where(Employees.employee_code == employee_code)
        return db.scalar(stmt)

    @staticmethod
    def _validate_employee_reference(
        db: Session,
        employee_code: str,
    ) -> str:
        normalized_employee_code = employee_code.strip()

        employee = ShiftService._get_employee_by_code(
            db=db,
            employee_code=normalized_employee_code,
        )
        if employee is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=EMPLOYEE_NOT_FOUND_DETAIL,
            )

        return normalized_employee_code

    @staticmethod
    def _get_shift(
        db: Session,
        shift_id: str,
        include_deleted: bool = False,
    ) -> Shift | None:
        stmt = select(Shift).where(Shift.shift_id == shift_id)

        if not include_deleted:
            stmt = stmt.where(Shift.mark_flag.is_(False))

        return db.scalar(stmt)

    @staticmethod
    def _get_shift_or_404(
        db: Session,
        shift_id: str,
        include_deleted: bool = False,
    ) -> Shift:
        shift = ShiftService._get_shift(
            db=db,
            shift_id=shift_id,
            include_deleted=include_deleted,
        )
        if shift is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=SHIFT_NOT_FOUND_DETAIL,
            )

        return shift

    @staticmethod
    def _validate_shift_data(data: dict[str, Any]) -> None:
        try:
            ShiftBase(**data)
        except ValidationError as e:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=jsonable_encoder(e.errors()),
            ) from e

    @staticmethod
    def _build_shift_validation_data(
        shift: Shift,
        update_data: dict[str, Any],
    ) -> dict[str, Any]:
        return {
            field: update_data.get(field, getattr(shift, field))
            for field in SHIFT_BUSINESS_FIELDS
        }

    @staticmethod
    def _ensure_not_duplicate(
        db: Session,
        data: dict[str, Any],
        exclude_shift_id: str | None = None,
    ) -> None:
        stmt = select(Shift).where(
            Shift.mark_flag.is_(False),
            func.lower(Shift.shift_code) == data["shift_code"].lower(),
            or_(
                Shift.effective_to.is_(None),
                Shift.effective_to >= data["effective_from"],
            ),
        )

        if data["effective_to"] is not None:
            stmt = stmt.where(Shift.effective_from <= data["effective_to"])

        if exclude_shift_id is not None:
            stmt = stmt.where(Shift.shift_id != exclude_shift_id)

        existing_shift = db.scalar(stmt)
        if existing_shift is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=DUPLICATE_SHIFT_DETAIL,
            )

    @staticmethod
    def _update_fields(
        instance: Shift,
        data: dict[str, Any],
    ) -> None:
        for field, value in data.items():
            setattr(instance, field, value)

    @staticmethod
    def _protect_operational_shift(db: Session, shift_id: str) -> None:
        # An inactive shift is rejected by session generation and legacy attendance.
        # Protect existing current assignments and reusable active designs as well.
        if db.execute(text("""SELECT 1 FROM at_schedule_item i
            JOIN at_schedule s ON s.schedule_code=i.schedule_code
            WHERE i.shift_code=:id AND i.is_current=1 AND s.is_current=1
            AND (s.is_active=1 OR s.operational=1) LIMIT 1"""), {"id": shift_id}).first():
            raise HTTPException(409, "กะงานนี้ถูกใช้ในตารางงาน กรุณาเปลี่ยนกะในตารางงานก่อนปิดใช้งาน")

        def contains_shift(value: Any) -> bool:
            if isinstance(value, dict):
                return str(value.get("shift_code")) == str(shift_id) or any(contains_shift(v) for v in value.values())
            if isinstance(value, list):
                return any(contains_shift(v) for v in value)
            return False

        queries = (
            """SELECT r.weekly_json, r.overrides_json FROM at_schedule_rolling_rule r
                JOIN at_schedule s ON s.schedule_code=r.schedule_code
                WHERE s.is_current=1 AND (s.is_active=1 OR s.operational=1)""",
            """SELECT i.rule FROM at_schedule_template_item i
                JOIN at_schedule_template d ON d.schedule_template_code=i.schedule_template_code WHERE d.is_active=1""",
        )
        for query in queries:
            for row in db.execute(text(query)):
                for raw in row:
                    if raw is None:
                        continue
                    try:
                        value = json.loads(raw) if isinstance(raw, str) else raw
                    except ValueError as exc:
                        raise HTTPException(409, "ไม่สามารถตรวจสอบการใช้งานกะได้") from exc
                    if contains_shift(value):
                        raise HTTPException(409, "กะงานนี้ถูกใช้ในตารางงานหรือแม่แบบ กรุณาเปลี่ยนกะก่อนปิดใช้งาน")

    @staticmethod
    def _set_shift_flags(
        db: Session,
        shift_id: str,
        updated_by: str,
        *,
        is_active: bool | None = None,
        mark_flag: bool | None = None,
    ) -> Shift:
        normalized_updated_by = ShiftService._validate_employee_reference(
            db=db,
            employee_code=updated_by,
        )

        shift = ShiftService._get_shift_or_404(
            db=db,
            shift_id=shift_id,
            include_deleted=False,
        )

        if mark_flag is not None:
            raise HTTPException(409, "ไม่สามารถลบกะงานที่บันทึกแล้วได้")
        if is_active is False and shift.is_active:
            ShiftService._protect_operational_shift(db, shift_id)

        if is_active is not None:
            shift.is_active = is_active

        shift.updated_by = normalized_updated_by

        ShiftService._commit_and_refresh(db, shift)

        return shift

    @staticmethod
    def create_shift(
        db: Session,
        payload: ShiftCreate,
    ) -> Shift:
        data = payload.model_dump()
        data["shift_name"] = data["shift_name"].strip()
        if db.scalar(select(Shift.shift_id).where(func.lower(func.trim(Shift.shift_name)) == data["shift_name"].lower(), Shift.mark_flag.is_(False)).limit(1)) is not None:
            raise HTTPException(409, "ชื่อนี้มีอยู่แล้ว กรุณาใช้ชื่ออื่น")
        # The migrated database allocates immutable codes.
        data["shift_code"] = "pending"  # Validation only; never persisted.
        data["created_by"] = ShiftService._validate_employee_reference(
            db=db,
            employee_code=data["created_by"],
        )

        ShiftService._validate_shift_data(
            {field: data[field] for field in SHIFT_BUSINESS_FIELDS}
        )

        if data.get("template_id") is not None:
            from app.models.shift_template import ShiftTemplate
            from .code_lookup import resolve_code
            data["template_id"] = resolve_code(db, "shift_template", data["template_id"])
            template = db.get(ShiftTemplate, data["template_id"])
            if template is None or template.mark_flag or not template.is_active:
                raise HTTPException(422, "Shift template is missing or inactive")
        data.pop("shift_code", None)
        shift = Shift(**data)

        db.add(shift)
        try:
            db.flush()
            db.refresh(shift)  # SQLite AFTER INSERT allocator owns the code.
        except SQLAlchemyError as e:
            db.rollback()
            if isinstance(e, IntegrityError) and "duplicate_shift_name" in str(e.orig):
                raise HTTPException(409, "ชื่อนี้มีอยู่แล้ว กรุณาใช้ชื่ออื่น") from e
            raise HTTPException(status_code=500, detail=DATABASE_ERROR_DETAIL) from e
        ShiftService._commit_and_refresh(db, shift)

        return shift

    @staticmethod
    def get_shifts(
        db: Session,
        skip: int = DBConstants.DEFAULT_PAGE_SKIP,
        limit: int = DBConstants.DEFAULT_PAGE_LIMIT,
        is_active: bool | None = None,
        include_deleted: bool = False,
    ) -> list[Shift]:
        stmt = select(Shift)

        if not include_deleted:
            stmt = stmt.where(Shift.mark_flag.is_(False))

        if is_active is not None:
            stmt = stmt.where(Shift.is_active.is_(is_active))

        stmt = stmt.order_by(Shift.shift_id.asc()).offset(skip).limit(limit)

        return list(db.scalars(stmt).all())

    @staticmethod
    def get_shift_by_id(
        db: Session,
        shift_id: str,
        include_deleted: bool = False,
    ) -> Shift:
        return ShiftService._get_shift_or_404(
            db=db,
            shift_id=shift_id,
            include_deleted=include_deleted,
        )

    @staticmethod
    def update_shift(
        db: Session,
        shift_id: str,
        payload: ShiftUpdate,
    ) -> Shift:
        ShiftService._get_shift_or_404(db, shift_id)
        raise HTTPException(409, "กะงานที่บันทึกแล้วไม่สามารถแก้ไขได้ กรุณาสร้างกะงานใหม่")

    @staticmethod
    def deactivate_shift(
        db: Session,
        shift_id: str,
        updated_by: str,
    ) -> Shift:
        return ShiftService._set_shift_flags(
            db=db,
            shift_id=shift_id,
            updated_by=updated_by,
            is_active=False,
        )

    @staticmethod
    def activate_shift(
        db: Session,
        shift_id: str,
        updated_by: str,
    ) -> Shift:
        return ShiftService._set_shift_flags(
            db=db,
            shift_id=shift_id,
            updated_by=updated_by,
            is_active=True,
        )

    @staticmethod
    def delete_shift(
        db: Session,
        shift_id: str,
        updated_by: str,
    ) -> Shift:
        ShiftService._get_shift_or_404(db, shift_id)
        raise HTTPException(409, "ไม่สามารถลบกะงานที่บันทึกแล้วได้")
