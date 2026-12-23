from __future__ import annotations

from fastapi import APIRouter, Depends, Path, Query, Response, status
from sqlalchemy.orm import Session
from sqlalchemy import select
from datetime import datetime
from zoneinfo import ZoneInfo
from app.core.table_registry import get_table

from app.api.dependencies.employee import employee_required
from app.core import get_db
from app.core.constants import DBConstants
from app.models.employees import Employees
from app.models.roles import Role
from app.schemas.site_location import (
    SiteLocationAction,
    SiteLocationCreate,
    SiteLocationResponse,
    SiteLocationUpdate,
)
from app.services.site_location import SiteLocationService, location_access, location_assigned, location_owner_codes

from app.api.dependencies.common.workspace_access import validated_location_mode, ManagementMode

router = APIRouter()


@router.post(
    "/",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_201_CREATED,
)
@employee_required
def create_site_location(
    payload: SiteLocationCreate,
    db: Session = Depends(get_db),
    mode: ManagementMode | None = Depends(validated_location_mode),
    actor: Employees = None,
) -> SiteLocationResponse:
    return SiteLocationService.create_site_location(
        db=db,
        payload=payload.model_copy(update={"created_by": actor.employee_code}),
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
    include_permissions: bool = Query(False),
    db: Session = Depends(get_db),
    mode: ManagementMode | None = Depends(validated_location_mode),
    _actor: Employees = None,
) -> list[SiteLocationResponse]:
    locations = SiteLocationService.get_site_locations(
        db=db,
        skip=skip,
        limit=limit,
        is_active=is_active,
        location_name=location_name,
    )
    if not include_permissions or not locations:
        return locations
    owners = location_owner_codes(db, _actor, mode=mode) if _actor.is_active else set()
    assignment = get_table(db, "at_location_assignment")
    filters = [assignment.c.location_code.in_([row.location_code for row in locations]), assignment.c.is_active == 1]
    if "employee_code" not in assignment.c:
        today = datetime.now(ZoneInfo("Asia/Bangkok")).date()
        filters.extend([assignment.c.is_deleted == 0, assignment.c.end_date >= today])
    assigned = set(db.scalars(select(assignment.c.location_code).where(*filters).distinct()).all())
    return [SiteLocationResponse.model_validate(row).model_copy(update={
        "can_manage": bool(_actor.is_active and (owners is None or row.created_by in owners)),
        "is_assigned": row.location_code in assigned,
    }) for row in locations]


@router.get("/{location_id}/management-permissions")
@employee_required
def location_permissions(location_id: int, db: Session = Depends(get_db), actor: Employees = None, mode: ManagementMode | None = Depends(validated_location_mode)):
    row = SiteLocationService.get_site_location_by_id(db, location_id)
    return {"can_manage": bool(actor.is_active and location_access(db, actor, row, mode=mode)),
            "is_assigned": location_assigned(db, row.location_code)}


@router.get(
    "/{location_id}",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_200_OK,
)
@employee_required(parameter="_actor")
def get_site_location_by_id(
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    mode: ManagementMode | None = Depends(validated_location_mode),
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
@employee_required
def update_site_location(
    payload: SiteLocationUpdate,
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    mode: ManagementMode | None = Depends(validated_location_mode),
    actor: Employees = None,
) -> SiteLocationResponse:
    role = db.get(Role, actor.role_id)
    can_edit_all = role is not None and role.role_name.strip().lower() in {"hr", "admin", "super admin"}
    return SiteLocationService.update_site_location(
        db=db,
        location_id=location_id,
        payload=payload.model_copy(update={"updated_by": actor.employee_code}),
        actor_code=actor.employee_code,
        can_edit_all=can_edit_all,
        actor=actor,
        mode=mode,
    )


@router.patch(
    "/{location_id}/deactivate",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_200_OK,
)
@employee_required
def deactivate_site_location(
    _payload: SiteLocationAction,
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    mode: ManagementMode | None = Depends(validated_location_mode),
    actor: Employees = None,
) -> SiteLocationResponse:
    return SiteLocationService.deactivate_site_location(
        db=db,
        location_id=location_id,
        updated_by=actor.employee_code,
        actor=actor,
        mode=mode,
    )


@router.patch(
    "/{location_id}/activate",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_200_OK,
)
@employee_required
def activate_site_location(
    _payload: SiteLocationAction,
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    mode: ManagementMode | None = Depends(validated_location_mode),
    actor: Employees = None,
) -> SiteLocationResponse:
    return SiteLocationService.activate_site_location(
        db=db,
        location_id=location_id,
        updated_by=actor.employee_code,
        actor=actor,
        mode=mode,
    )


@router.delete(
    "/{location_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
@employee_required
def delete_site_location(
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    mode: ManagementMode | None = Depends(validated_location_mode),
    actor: Employees = None,
) -> Response:
    SiteLocationService.delete_site_location(
        db=db,
        location_id=location_id,
        updated_by=actor.employee_code,
        actor=actor,
        mode=mode,
    )

    return Response(status_code=status.HTTP_204_NO_CONTENT)
