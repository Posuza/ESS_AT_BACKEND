from __future__ import annotations

from fastapi import APIRouter, Depends, Path, Query, Response, status
from sqlalchemy.orm import Session

from app.api.dependencies.authorization.admin import admin_required
from app.api.dependencies.employee import employee_required
from app.core import get_db
from app.core.constants import DBConstants
from app.models.employees import Employees
from app.schemas.site_location import (
    SiteLocationAction,
    SiteLocationCreate,
    SiteLocationResponse,
    SiteLocationUpdate,
)
from app.services.site_location import SiteLocationService

router = APIRouter()


@router.post(
    "/",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_201_CREATED,
)
@admin_required(parameter="admin")
def create_site_location(
    payload: SiteLocationCreate,
    db: Session = Depends(get_db),
    admin: Employees = None,
) -> SiteLocationResponse:
    return SiteLocationService.create_site_location(
        db=db,
        payload=payload.model_copy(update={"created_by": admin.employee_code}),
    )


@router.get(
    "/",
    response_model=list[SiteLocationResponse],
    status_code=status.HTTP_200_OK,
)
@employee_required(parameter="_actor")
def get_site_locations(
    skip: int = Query(DBConstants.DEFAULT_PAGE_SKIP, ge=0),
    limit: int = Query(
        DBConstants.DEFAULT_PAGE_LIMIT,
        ge=1,
        le=DBConstants.MAX_PAGE_LIMIT,
    ),
    is_active: bool | None = Query(default=None),
    location_name: str | None = Query(
        default=None,
        min_length=1,
        max_length=DBConstants.LOCATION_NAME_LENGTH,
    ),
    db: Session = Depends(get_db),
    _actor: Employees = None,
) -> list[SiteLocationResponse]:
    return SiteLocationService.get_site_locations(
        db=db,
        skip=skip,
        limit=limit,
        is_active=is_active,
        location_name=location_name,
    )


@router.get(
    "/{location_id}",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_200_OK,
)
@employee_required(parameter="_actor")
def get_site_location_by_id(
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    _actor: Employees = None,
) -> SiteLocationResponse:
    return SiteLocationService.get_site_location_by_id(
        db=db,
        location_id=location_id,
    )


@router.patch(
    "/{location_id}",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_200_OK,
)
@admin_required(parameter="admin")
def update_site_location(
    payload: SiteLocationUpdate,
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    admin: Employees = None,
) -> SiteLocationResponse:
    return SiteLocationService.update_site_location(
        db=db,
        location_id=location_id,
        payload=payload.model_copy(update={"updated_by": admin.employee_code}),
        actor_code=admin.employee_code,
        can_edit_all=True,
    )


@router.patch(
    "/{location_id}/deactivate",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_200_OK,
)
@admin_required(parameter="admin")
def deactivate_site_location(
    _payload: SiteLocationAction,
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    admin: Employees = None,
) -> SiteLocationResponse:
    return SiteLocationService.deactivate_site_location(
        db=db,
        location_id=location_id,
        updated_by=admin.employee_code,
    )


@router.patch(
    "/{location_id}/activate",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_200_OK,
)
@admin_required(parameter="admin")
def activate_site_location(
    _payload: SiteLocationAction,
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    admin: Employees = None,
) -> SiteLocationResponse:
    return SiteLocationService.activate_site_location(
        db=db,
        location_id=location_id,
        updated_by=admin.employee_code,
    )


@router.delete(
    "/{location_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
@admin_required(parameter="admin")
def delete_site_location(
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    admin: Employees = None,
) -> Response:
    SiteLocationService.delete_site_location(
        db=db,
        location_id=location_id,
        updated_by=admin.employee_code,
    )

    return Response(status_code=status.HTTP_204_NO_CONTENT)
