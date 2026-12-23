from __future__ import annotations

from typing import Any
from datetime import datetime
from zoneinfo import ZoneInfo
from app.core.table_registry import get_table
from app.core.code_sequences import writer_lock
from app.api.dependencies.team import resolve_management_scope, visible_management_employee_codes

from fastapi import HTTPException, status
from sqlalchemy import exists, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.constants import DBConstants
from app.core.error_messages import (
    EMPLOYEE_NOT_FOUND_DETAIL,
    INVALID_REFERENCE_DETAIL,
    SITE_LOCATION_NOT_FOUND_DETAIL,
)
from app.models.employees import Employees
from app.models.site_location import SiteLocation
from app.schemas.site_location import (
    SiteLocationCreate,
    SiteLocationUpdate,
)


LOCATION_ASSIGNED_MESSAGE = "สถานที่นี้ถูกกำหนดอยู่ในกลุ่มสิทธิ์สถานที่ กรุณานำสถานที่ออกจากกลุ่มก่อนเปลี่ยนสถานะหรือลบ"

def location_owner_codes(db, actor, *, mode=None):
    if mode is not None:
        from app.api.dependencies.common.workspace_access import resolve_selected_scope
        selected = resolve_selected_scope(db, actor, mode)
        if selected is None:
            raise HTTPException(403, "Management permission required")
        if selected.kind == "ALL":
            return None
    scope = resolve_management_scope(db, actor, team_only=(mode == "team"))
    if scope and scope.kind == "ALL":
        return None
    return {actor.employee_code, *visible_management_employee_codes(db, actor, team_only=True)}

def location_assigned(db, code):
    t = get_table(db, "at_location_assignment")
    if 'employee_code' in t.c:
        return bool(db.scalar(select(exists().where(t.c.location_code==code,t.c.is_active==1))))
    today = datetime.now(ZoneInfo("Asia/Bangkok")).date()
    return bool(db.scalar(select(exists().where(
        t.c.location_code == code, t.c.is_active == 1,
        t.c.is_deleted == 0, t.c.end_date >= today))))

def location_access(db, actor, location, *, mode=None):
    owners = location_owner_codes(db, actor, mode=mode)
    return owners is None or location.created_by in owners

def require_location_access(db, actor, location, *, mode=None):
    if not actor.is_active or not location_access(db, actor, location, mode=mode):
        raise HTTPException(403, "Only your own or authorized team locations may be modified")

def require_unassigned_location(db, location):
    if location_assigned(db, location.location_code):
        raise HTTPException(409, LOCATION_ASSIGNED_MESSAGE)


class SiteLocationService:
    @staticmethod
    def _commit(
        db: Session,
        site_location: SiteLocation | None = None,
    ) -> None:
        try:
            db.commit()

            if site_location is not None:
                db.refresh(site_location)

        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=INVALID_REFERENCE_DETAIL,
            ) from exc

    @staticmethod
    def _ensure_exists(
        db: Session,
        column: Any,
        value: Any,
        error_detail: str,
    ) -> None:
        stmt = select(exists().where(column == value))

        if not db.scalar(stmt):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=error_detail,
            )

    @staticmethod
    def _validate_employee_exists(
        db: Session,
        employee_code: str,
    ) -> None:
        SiteLocationService._ensure_exists(
            db=db,
            column=Employees.employee_code,
            value=employee_code,
            error_detail=EMPLOYEE_NOT_FOUND_DETAIL,
        )

    @staticmethod
    def _get_existing_site_location(
        db: Session,
        location_id: int,
    ) -> SiteLocation:
        stmt = select(SiteLocation).where(
            SiteLocation.location_id == location_id,
        )

        site_location = db.scalar(stmt)

        if site_location is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=SITE_LOCATION_NOT_FOUND_DETAIL,
            )

        return site_location

    @staticmethod
    def create_site_location(
        db: Session,
        payload: SiteLocationCreate,
    ) -> SiteLocation:
        data = payload.model_dump()
        SiteLocationService._validate_employee_exists(
            db=db,
            employee_code=data["created_by"],
        )

        site_location = SiteLocation(
            **data,
        )

        db.add(site_location)

        SiteLocationService._commit(
            db=db,
            site_location=site_location,
        )

        return site_location

    @staticmethod
    def get_site_location_by_id(
        db: Session,
        location_id: int,
    ) -> SiteLocation:
        return SiteLocationService._get_existing_site_location(
            db=db,
            location_id=location_id,
        )

    @staticmethod
    def get_site_locations(
        db: Session,
        skip: int = DBConstants.DEFAULT_PAGE_SKIP,
        limit: int = DBConstants.DEFAULT_PAGE_LIMIT,
        is_active: bool | None = None,
        location_name: str | None = None,
    ) -> list[SiteLocation]:
        stmt = select(SiteLocation)

        if is_active is not None:
            stmt = stmt.where(SiteLocation.is_active.is_(is_active))

        clean_location_name = (
            location_name.strip() if location_name is not None else None
        )
        if clean_location_name:
            stmt = stmt.where(SiteLocation.location_name.contains(clean_location_name))

        stmt = (
            stmt.order_by(
                SiteLocation.location_id.asc(),
            )
            .offset(skip)
            .limit(limit)
        )

        return list(db.scalars(stmt).all())

    @staticmethod
    def update_site_location(
        db: Session,
        location_id: int,
        payload: SiteLocationUpdate,
        actor_code: str,
        can_edit_all: bool,
        actor: Employees | None = None,
        mode: str | None = None,
    ) -> SiteLocation:
        writer_lock(db)
        site_location = SiteLocationService._get_existing_site_location(
            db=db,
            location_id=location_id,
        )

        if actor is not None:
            require_location_access(db, actor, site_location, mode=mode)
        elif not can_edit_all and site_location.created_by != actor_code:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only the creator or HR/Admin may update this location",
            )

        update_data = payload.model_dump(exclude_unset=True)
        # Assigned locations may be edited by authorized owners/managers.
        # Changing active status remains prohibited while assignments exist.
        if "is_active" in update_data and update_data["is_active"] != site_location.is_active:
            require_unassigned_location(db, site_location)
        updated_by = update_data.pop("updated_by")

        SiteLocationService._validate_employee_exists(
            db=db,
            employee_code=updated_by,
        )

        for field, value in update_data.items():
            setattr(site_location, field, value)

        site_location.updated_by = updated_by

        SiteLocationService._commit(
            db=db,
            site_location=site_location,
        )

        return site_location

    @staticmethod
    def deactivate_site_location(
        db: Session,
        location_id: int,
        updated_by: str,
        actor: Employees | None = None,
        mode: str | None = None,
    ) -> SiteLocation:
        SiteLocationService._validate_employee_exists(
            db=db,
            employee_code=updated_by,
        )

        writer_lock(db)
        site_location = SiteLocationService._get_existing_site_location(
            db=db,
            location_id=location_id,
        )

        if actor is not None:
            require_location_access(db, actor, site_location, mode=mode)
        require_unassigned_location(db, site_location)
        site_location.is_active = False
        site_location.updated_by = updated_by

        SiteLocationService._commit(
            db=db,
            site_location=site_location,
        )

        return site_location

    @staticmethod
    def activate_site_location(
        db: Session,
        location_id: int,
        updated_by: str,
        actor: Employees | None = None,
        mode: str | None = None,
    ) -> SiteLocation:
        SiteLocationService._validate_employee_exists(
            db=db,
            employee_code=updated_by,
        )

        writer_lock(db)
        site_location = SiteLocationService._get_existing_site_location(
            db=db,
            location_id=location_id,
        )

        if actor is not None:
            require_location_access(db, actor, site_location, mode=mode)
        require_unassigned_location(db, site_location)
        site_location.is_active = True
        site_location.updated_by = updated_by

        SiteLocationService._commit(
            db=db,
            site_location=site_location,
        )

        return site_location

    @staticmethod
    def delete_site_location(
        db: Session,
        location_id: int,
        updated_by: str,
        actor: Employees | None = None,
        mode: str | None = None,
    ) -> None:
        SiteLocationService._validate_employee_exists(
            db=db,
            employee_code=updated_by,
        )

        writer_lock(db)
        site_location = SiteLocationService._get_existing_site_location(
            db=db,
            location_id=location_id,
        )

        if actor is not None:
            require_location_access(db, actor, site_location, mode=mode)
        require_unassigned_location(db, site_location)
        site_location.is_active = False
        site_location.updated_by = updated_by

        SiteLocationService._commit(db=db)
