from __future__ import annotations

from typing import Any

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
        if not data["radius_status"]:
            data["radius_status"] = DBConstants.DEFAULT_RADIUS_STATUS
        if data["radius_status"] == DBConstants.DEFAULT_RADIUS_STATUS and not data["radius_status_color"]:
            data["radius_status_color"] = DBConstants.DEFAULT_RADIUS_STATUS_COLOR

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
    ) -> SiteLocation:
        site_location = SiteLocationService._get_existing_site_location(
            db=db,
            location_id=location_id,
        )

        if not can_edit_all and site_location.created_by != actor_code:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only the creator or HR/Admin may update this location",
            )

        update_data = payload.model_dump(exclude_unset=True)
        updated_by = update_data.pop("updated_by")

        if "radius_status" in update_data:
            update_data["radius_status"] = update_data["radius_status"] or DBConstants.DEFAULT_RADIUS_STATUS
            if update_data["radius_status"] == DBConstants.DEFAULT_RADIUS_STATUS and not update_data.get("radius_status_color"):
                update_data["radius_status_color"] = DBConstants.DEFAULT_RADIUS_STATUS_COLOR
        elif "radius_status_color" in update_data and update_data["radius_status_color"] is None and site_location.radius_status == DBConstants.DEFAULT_RADIUS_STATUS:
            update_data["radius_status_color"] = DBConstants.DEFAULT_RADIUS_STATUS_COLOR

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
    ) -> SiteLocation:
        SiteLocationService._validate_employee_exists(
            db=db,
            employee_code=updated_by,
        )

        site_location = SiteLocationService._get_existing_site_location(
            db=db,
            location_id=location_id,
        )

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
    ) -> SiteLocation:
        SiteLocationService._validate_employee_exists(
            db=db,
            employee_code=updated_by,
        )

        site_location = SiteLocationService._get_existing_site_location(
            db=db,
            location_id=location_id,
        )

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
    ) -> None:
        SiteLocationService._validate_employee_exists(
            db=db,
            employee_code=updated_by,
        )

        site_location = SiteLocationService._get_existing_site_location(
            db=db,
            location_id=location_id,
        )

        site_location.is_active = False
        site_location.updated_by = updated_by

        SiteLocationService._commit(db=db)
