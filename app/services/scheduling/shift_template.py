from __future__ import annotations

from typing import Any, Final

from fastapi import HTTPException, status
from fastapi.encoders import jsonable_encoder
from pydantic import ValidationError
from sqlalchemy import func, or_, select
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
from app.models.shift_template import ShiftTemplate as Shift
from app.schemas.shift import ShiftTemplateBase, ShiftTemplateCreate, ShiftTemplateUpdate


SHIFT_BUSINESS_FIELDS: Final[tuple[str, ...]] = (
    "checkin_location_type",
    "checkin_location_id",
    "checkin_group_code",
    "checkout_location_type",
    "checkout_location_id",
    "checkout_group_code",

    "shift_type",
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


class ShiftTemplateService:

    # ESS_TEMPLATE_LOCATIONS_V1
    @staticmethod
    def _validate_locations(db, data):
        from sqlalchemy import text
        for kind in ('checkin', 'checkout'):
            mode, site, group = (data.get(kind+'_'+key) for key in ('location_type','location_id','group_code'))
            if data.get('shift_type') in ('OFF','HOLIDAY') and mode not in (None,'UNSPECIFIED'):
                raise HTTPException(422, 'Rest templates cannot require attendance locations')
            if mode == 'SPECIFIED':
                if site is None or group is not None:
                    raise HTTPException(422, 'SPECIFIED requires one location and no group')
                if db.execute(text('SELECT 1 FROM at_site_location WHERE location_id=:id AND is_active=1'), {'id':site}).first() is None:
                    raise HTTPException(422, 'Location is not active')
            elif mode == 'MULTI_GROUP_ASSIGNMENT':
                if site is not None or group is not None:
                    raise HTTPException(422, 'Automatic group policy cannot specify a site or group')
            elif mode == 'GROUP_ASSIGNMENT':
                if site is not None or not group:
                    raise HTTPException(422, 'Select one group and no individual location')
                if db.execute(text('SELECT 1 FROM at_user_group WHERE group_code=:code AND is_active=1 AND is_deleted=0'), {'code':group}).first() is None:
                    raise HTTPException(422, 'Group is not active')
            elif mode in (None,'UNSPECIFIED'):
                if site is not None or group is not None:
                    raise HTTPException(422, 'Unspecified location cannot include a site or group')
            else:
                raise HTTPException(422, 'Invalid template location type')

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

        employee = ShiftTemplateService._get_employee_by_code(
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
        shift = ShiftTemplateService._get_shift(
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
            ShiftTemplateBase(**data)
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
    def _set_shift_flags(
        db: Session,
        shift_id: str,
        updated_by: str,
        *,
        is_active: bool | None = None,
        mark_flag: bool | None = None,
    ) -> Shift:
        normalized_updated_by = ShiftTemplateService._validate_employee_reference(
            db=db,
            employee_code=updated_by,
        )

        shift = ShiftTemplateService._get_shift_or_404(
            db=db,
            shift_id=shift_id,
            include_deleted=False,
        )


        if is_active is not None:
            shift.is_active = is_active

        if mark_flag is not None:
            shift.mark_flag = mark_flag

        shift.updated_by = normalized_updated_by

        ShiftTemplateService._commit_and_refresh(db, shift)

        return shift

    @staticmethod
    def create_shift(
        db: Session,
        payload: ShiftTemplateCreate,
    ) -> Shift:
        data = payload.model_dump()
        data["shift_name"] = data["shift_name"].strip()
        if db.scalar(select(Shift.shift_id).where(func.lower(func.trim(Shift.shift_name)) == data["shift_name"].lower(), Shift.mark_flag.is_(False)).limit(1)) is not None:
            raise HTTPException(409, "ชื่อนี้มีอยู่แล้ว กรุณาใช้ชื่ออื่น")
        # The migrated database allocates immutable codes.
        data["shift_code"] = "pending"  # Validation only; never persisted.
        data["created_by"] = ShiftTemplateService._validate_employee_reference(
            db=db,
            employee_code=data["created_by"],
        )

        ShiftTemplateService._validate_shift_data(
            {field: data[field] for field in SHIFT_BUSINESS_FIELDS}
        )

        ShiftTemplateService._validate_locations(db, data)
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
        ShiftTemplateService._commit_and_refresh(db, shift)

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
        return ShiftTemplateService._get_shift_or_404(
            db=db,
            shift_id=shift_id,
            include_deleted=include_deleted,
        )

    @staticmethod
    def update_shift(
        db: Session,
        shift_id: str,
        payload: ShiftTemplateUpdate,
    ) -> Shift:
        update_data = payload.model_dump(exclude_unset=True)

        update_data["updated_by"] = ShiftTemplateService._validate_employee_reference(
            db=db,
            employee_code=update_data["updated_by"],
        )

        shift = ShiftTemplateService._get_shift_or_404(
            db=db,
            shift_id=shift_id,
            include_deleted=False,
        )


        if "shift_code" in update_data and update_data.pop("shift_code") != shift.shift_code:
            raise HTTPException(422, "Shift codes are generated automatically and cannot be changed")

        if "shift_name" in update_data:
            update_data["shift_name"] = update_data["shift_name"].strip()
            if update_data["shift_name"].lower() != shift.shift_name.strip().lower() and db.scalar(select(Shift.shift_id).where(func.lower(func.trim(Shift.shift_name)) == update_data["shift_name"].lower(), Shift.mark_flag.is_(False), Shift.shift_id != shift_id).limit(1)) is not None:
                raise HTTPException(409, "ชื่อนี้มีอยู่แล้ว กรุณาใช้ชื่ออื่น")
        validation_data = ShiftTemplateService._build_shift_validation_data(
            shift=shift,
            update_data=update_data,
        )
        ShiftTemplateService._validate_shift_data(validation_data)
        if any(k in update_data for k in ('checkin_location_type', 'checkin_location_id', 'checkin_group_code', 'checkout_location_type', 'checkout_location_id', 'checkout_group_code', 'shift_type')):
            ShiftTemplateService._validate_locations(db, validation_data)
        ShiftTemplateService._ensure_not_duplicate(
            db=db,
            data=validation_data,
            exclude_shift_id=shift_id,
        )

        ShiftTemplateService._update_fields(
            instance=shift,
            data=update_data,
        )

        ShiftTemplateService._commit_and_refresh(db, shift)

        return shift

    @staticmethod
    def deactivate_shift(
        db: Session,
        shift_id: str,
        updated_by: str,
    ) -> Shift:
        return ShiftTemplateService._set_shift_flags(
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
        return ShiftTemplateService._set_shift_flags(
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
        return ShiftTemplateService._set_shift_flags(
            db=db,
            shift_id=shift_id,
            updated_by=updated_by,
            is_active=False,
            mark_flag=True,
        )
