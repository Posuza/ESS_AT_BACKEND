from __future__ import annotations

from fastapi import APIRouter, Depends, Path, Query, Response, status
from sqlalchemy.orm import Session
from sqlalchemy import select
from datetime import datetime
from zoneinfo import ZoneInfo
from app.core.table_registry import get_table

from app.api.dependencies.employee import employee_required
from app.api.dependencies.hr import hr_required
from app.api.dependencies.team import team_required
from app.services.management_capabilities import team_employee_codes
from app.api.dependencies.admin import admin_required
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
from app.services.site_location import SiteLocationService, location_access, location_assigned



router = APIRouter()


def create_site_location(
    payload: SiteLocationCreate,
    db: Session = Depends(get_db),
    owner_codes: set[str] | None = frozenset(),
    actor: Employees = None,
) -> SiteLocationResponse:
    return SiteLocationService.create_site_location(
        db=db,
        payload=payload.model_copy(update={"created_by": actor.employee_code}),
    )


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
    owner_codes: set[str] | None = frozenset(),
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
    owners = owner_codes if _actor.is_active else set()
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


def location_permissions(location_id: int, db: Session = Depends(get_db), actor: Employees = None, owner_codes: set[str] | None = frozenset()):
    row = SiteLocationService.get_site_location_by_id(db, location_id)
    return {"can_manage": bool(actor.is_active and location_access(db, actor, row, owner_codes=owner_codes)),
            "is_assigned": location_assigned(db, row.location_code)}


def get_site_location_by_id(
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    owner_codes: set[str] | None = frozenset(),
    _actor: Employees = None,
) -> SiteLocationResponse:
    return SiteLocationService.get_site_location_by_id(
        db=db,
        location_id=location_id,
    )


def update_site_location(
    payload: SiteLocationUpdate,
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    owner_codes: set[str] | None = frozenset(),
    actor: Employees = None,
) -> SiteLocationResponse:
    can_edit_all = owner_codes is None
    return SiteLocationService.update_site_location(
        db=db,
        location_id=location_id,
        payload=payload.model_copy(update={"updated_by": actor.employee_code}),
        actor_code=actor.employee_code,
        can_edit_all=can_edit_all,
        actor=actor,
        owner_codes=owner_codes,
    )


def deactivate_site_location(
    _payload: SiteLocationAction,
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    owner_codes: set[str] | None = frozenset(),
    actor: Employees = None,
) -> SiteLocationResponse:
    return SiteLocationService.deactivate_site_location(
        db=db,
        location_id=location_id,
        updated_by=actor.employee_code,
        actor=actor,
        owner_codes=owner_codes,
    )


def activate_site_location(
    _payload: SiteLocationAction,
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    owner_codes: set[str] | None = frozenset(),
    actor: Employees = None,
) -> SiteLocationResponse:
    return SiteLocationService.activate_site_location(
        db=db,
        location_id=location_id,
        updated_by=actor.employee_code,
        actor=actor,
        owner_codes=owner_codes,
    )


def delete_site_location(
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    owner_codes: set[str] | None = frozenset(),
    actor: Employees = None,
) -> Response:
    SiteLocationService.delete_site_location(
        db=db,
        location_id=location_id,
        updated_by=actor.employee_code,
        actor=actor,
        owner_codes=owner_codes,
    )

    return Response(status_code=status.HTTP_204_NO_CONTENT)


# Explicit guarded routes; shared handlers are not exposed directly.
@router.post(
    "/hr/locations/site-locations/",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_201_CREATED,
)
@hr_required(parameter="actor")
def hr_create_site_location(
    payload: SiteLocationCreate,
    db: Session = Depends(get_db),
    actor: Employees = None) -> SiteLocationResponse:
    return create_site_location(payload=payload, db=db, actor=actor, owner_codes=None)

@router.post(
    "/team/locations/site-locations/",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_201_CREATED,
)
@team_required(parameter="actor")
def team_create_site_location(
    payload: SiteLocationCreate,
    db: Session = Depends(get_db),
    actor: Employees = None) -> SiteLocationResponse:
    return create_site_location(payload=payload, db=db, actor=actor, owner_codes={actor.employee_code, *team_employee_codes(db, actor)})

@router.post(
    "/admin/locations/site-locations/",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_201_CREATED,
)
@admin_required(parameter="actor")
def admin_create_site_location(
    payload: SiteLocationCreate,
    db: Session = Depends(get_db),
    actor: Employees = None) -> SiteLocationResponse:
    return create_site_location(payload=payload, db=db, actor=actor, owner_codes=None)

@router.get(
    "/hr/locations/site-locations/",
    response_model=list[SiteLocationResponse],
    status_code=status.HTTP_200_OK,
)
@hr_required(parameter="_actor")
def hr_get_site_locations(
    skip: int = Query(DBConstants.DEFAULT_PAGE_SKIP, ge=0),
    limit: int = Query(
        DBConstants.DEFAULT_PAGE_LIMIT,
        ge=1,
        le=DBConstants.MAX_PAGE_LIMIT),
    is_active: bool | None = Query(default=None),
    location_name: str | None = Query(
        default=None,
        min_length=1,
        max_length=DBConstants.LOCATION_NAME_LENGTH),
    include_permissions: bool = Query(False),
    db: Session = Depends(get_db),
    _actor: Employees = None) -> list[SiteLocationResponse]:
    return get_site_locations(skip=skip, limit=limit, is_active=is_active, location_name=location_name, include_permissions=include_permissions, db=db, _actor=_actor, owner_codes=None)

@router.get(
    "/team/locations/site-locations/",
    response_model=list[SiteLocationResponse],
    status_code=status.HTTP_200_OK,
)
@team_required(parameter="_actor")
def team_get_site_locations(
    skip: int = Query(DBConstants.DEFAULT_PAGE_SKIP, ge=0),
    limit: int = Query(
        DBConstants.DEFAULT_PAGE_LIMIT,
        ge=1,
        le=DBConstants.MAX_PAGE_LIMIT),
    is_active: bool | None = Query(default=None),
    location_name: str | None = Query(
        default=None,
        min_length=1,
        max_length=DBConstants.LOCATION_NAME_LENGTH),
    include_permissions: bool = Query(False),
    db: Session = Depends(get_db),
    _actor: Employees = None) -> list[SiteLocationResponse]:
    return get_site_locations(skip=skip, limit=limit, is_active=is_active, location_name=location_name, include_permissions=include_permissions, db=db, _actor=_actor, owner_codes={_actor.employee_code, *team_employee_codes(db, _actor)})

@router.get(
    "/admin/locations/site-locations/",
    response_model=list[SiteLocationResponse],
    status_code=status.HTTP_200_OK,
)
@admin_required(parameter="_actor")
def admin_get_site_locations(
    skip: int = Query(DBConstants.DEFAULT_PAGE_SKIP, ge=0),
    limit: int = Query(
        DBConstants.DEFAULT_PAGE_LIMIT,
        ge=1,
        le=DBConstants.MAX_PAGE_LIMIT),
    is_active: bool | None = Query(default=None),
    location_name: str | None = Query(
        default=None,
        min_length=1,
        max_length=DBConstants.LOCATION_NAME_LENGTH),
    include_permissions: bool = Query(False),
    db: Session = Depends(get_db),
    _actor: Employees = None) -> list[SiteLocationResponse]:
    return get_site_locations(skip=skip, limit=limit, is_active=is_active, location_name=location_name, include_permissions=include_permissions, db=db, _actor=_actor, owner_codes=None)

@router.get(
    "/site-locations/",
    response_model=list[SiteLocationResponse],
    status_code=status.HTTP_200_OK,
)
@employee_required(parameter="_actor")
def employee_get_site_locations(
    skip: int = Query(DBConstants.DEFAULT_PAGE_SKIP, ge=0),
    limit: int = Query(
        DBConstants.DEFAULT_PAGE_LIMIT,
        ge=1,
        le=DBConstants.MAX_PAGE_LIMIT),
    is_active: bool | None = Query(default=None),
    location_name: str | None = Query(
        default=None,
        min_length=1,
        max_length=DBConstants.LOCATION_NAME_LENGTH),
    include_permissions: bool = Query(False),
    db: Session = Depends(get_db),
    _actor: Employees = None) -> list[SiteLocationResponse]:
    return get_site_locations(skip=skip, limit=limit, is_active=is_active, location_name=location_name, include_permissions=include_permissions, db=db, _actor=_actor, owner_codes=frozenset())

@router.get("/hr/locations/site-locations/{location_id}/management-permissions")
@hr_required(parameter="actor")
def hr_location_permissions(location_id: int, db: Session = Depends(get_db), actor: Employees = None):
    return location_permissions(location_id=location_id, db=db, actor=actor, owner_codes=None)

@router.get("/team/locations/site-locations/{location_id}/management-permissions")
@team_required(parameter="actor")
def team_location_permissions(location_id: int, db: Session = Depends(get_db), actor: Employees = None):
    return location_permissions(location_id=location_id, db=db, actor=actor, owner_codes={actor.employee_code, *team_employee_codes(db, actor)})

@router.get("/admin/locations/site-locations/{location_id}/management-permissions")
@admin_required(parameter="actor")
def admin_location_permissions(location_id: int, db: Session = Depends(get_db), actor: Employees = None):
    return location_permissions(location_id=location_id, db=db, actor=actor, owner_codes=None)

@router.get(
    "/hr/locations/site-locations/{location_id}",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_200_OK,
)
@hr_required(parameter="_actor")
def hr_get_site_location_by_id(
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    _actor: Employees = None) -> SiteLocationResponse:
    return get_site_location_by_id(location_id=location_id, db=db, _actor=_actor, owner_codes=None)

@router.get(
    "/team/locations/site-locations/{location_id}",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_200_OK,
)
@team_required(parameter="_actor")
def team_get_site_location_by_id(
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    _actor: Employees = None) -> SiteLocationResponse:
    return get_site_location_by_id(location_id=location_id, db=db, _actor=_actor, owner_codes={_actor.employee_code, *team_employee_codes(db, _actor)})

@router.get(
    "/admin/locations/site-locations/{location_id}",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_200_OK,
)
@admin_required(parameter="_actor")
def admin_get_site_location_by_id(
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    _actor: Employees = None) -> SiteLocationResponse:
    return get_site_location_by_id(location_id=location_id, db=db, _actor=_actor, owner_codes=None)

@router.get(
    "/site-locations/{location_id}",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_200_OK,
)
@employee_required(parameter="_actor")
def employee_get_site_location_by_id(
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    _actor: Employees = None) -> SiteLocationResponse:
    return get_site_location_by_id(location_id=location_id, db=db, _actor=_actor, owner_codes=frozenset())

@router.patch(
    "/hr/locations/site-locations/{location_id}",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_200_OK,
)
@hr_required(parameter="actor")
def hr_update_site_location(
    payload: SiteLocationUpdate,
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    actor: Employees = None) -> SiteLocationResponse:
    return update_site_location(payload=payload, location_id=location_id, db=db, actor=actor, owner_codes=None)

@router.patch(
    "/team/locations/site-locations/{location_id}",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_200_OK,
)
@team_required(parameter="actor")
def team_update_site_location(
    payload: SiteLocationUpdate,
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    actor: Employees = None) -> SiteLocationResponse:
    return update_site_location(payload=payload, location_id=location_id, db=db, actor=actor, owner_codes={actor.employee_code, *team_employee_codes(db, actor)})

@router.patch(
    "/admin/locations/site-locations/{location_id}",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_200_OK,
)
@admin_required(parameter="actor")
def admin_update_site_location(
    payload: SiteLocationUpdate,
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    actor: Employees = None) -> SiteLocationResponse:
    return update_site_location(payload=payload, location_id=location_id, db=db, actor=actor, owner_codes=None)

@router.patch(
    "/hr/locations/site-locations/{location_id}/deactivate",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_200_OK,
)
@hr_required(parameter="actor")
def hr_deactivate_site_location(
    _payload: SiteLocationAction,
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    actor: Employees = None) -> SiteLocationResponse:
    return deactivate_site_location(_payload=_payload, location_id=location_id, db=db, actor=actor, owner_codes=None)

@router.patch(
    "/team/locations/site-locations/{location_id}/deactivate",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_200_OK,
)
@team_required(parameter="actor")
def team_deactivate_site_location(
    _payload: SiteLocationAction,
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    actor: Employees = None) -> SiteLocationResponse:
    return deactivate_site_location(_payload=_payload, location_id=location_id, db=db, actor=actor, owner_codes={actor.employee_code, *team_employee_codes(db, actor)})

@router.patch(
    "/admin/locations/site-locations/{location_id}/deactivate",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_200_OK,
)
@admin_required(parameter="actor")
def admin_deactivate_site_location(
    _payload: SiteLocationAction,
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    actor: Employees = None) -> SiteLocationResponse:
    return deactivate_site_location(_payload=_payload, location_id=location_id, db=db, actor=actor, owner_codes=None)

@router.patch(
    "/hr/locations/site-locations/{location_id}/activate",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_200_OK,
)
@hr_required(parameter="actor")
def hr_activate_site_location(
    _payload: SiteLocationAction,
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    actor: Employees = None) -> SiteLocationResponse:
    return activate_site_location(_payload=_payload, location_id=location_id, db=db, actor=actor, owner_codes=None)

@router.patch(
    "/team/locations/site-locations/{location_id}/activate",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_200_OK,
)
@team_required(parameter="actor")
def team_activate_site_location(
    _payload: SiteLocationAction,
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    actor: Employees = None) -> SiteLocationResponse:
    return activate_site_location(_payload=_payload, location_id=location_id, db=db, actor=actor, owner_codes={actor.employee_code, *team_employee_codes(db, actor)})

@router.patch(
    "/admin/locations/site-locations/{location_id}/activate",
    response_model=SiteLocationResponse,
    status_code=status.HTTP_200_OK,
)
@admin_required(parameter="actor")
def admin_activate_site_location(
    _payload: SiteLocationAction,
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    actor: Employees = None) -> SiteLocationResponse:
    return activate_site_location(_payload=_payload, location_id=location_id, db=db, actor=actor, owner_codes=None)

@router.delete(
    "/hr/locations/site-locations/{location_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
@hr_required(parameter="actor")
def hr_delete_site_location(
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    actor: Employees = None) -> Response:
    return delete_site_location(location_id=location_id, db=db, actor=actor, owner_codes=None)

@router.delete(
    "/team/locations/site-locations/{location_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
@team_required(parameter="actor")
def team_delete_site_location(
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    actor: Employees = None) -> Response:
    return delete_site_location(location_id=location_id, db=db, actor=actor, owner_codes={actor.employee_code, *team_employee_codes(db, actor)})

@router.delete(
    "/admin/locations/site-locations/{location_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
@admin_required(parameter="actor")
def admin_delete_site_location(
    location_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    actor: Employees = None) -> Response:
    return delete_site_location(location_id=location_id, db=db, actor=actor, owner_codes=None)
