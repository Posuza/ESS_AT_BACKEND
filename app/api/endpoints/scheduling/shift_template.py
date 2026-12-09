from __future__ import annotations

from fastapi import APIRouter, Depends, Path, Query, Response, status
from sqlalchemy.orm import Session

from app.api.dependencies import authen, simple_authorize
from app.models.employees import Employees
from app.models.shift_template import ShiftTemplate
from app.models.attendance_schedule import ScheduleDesignItem
from sqlalchemy import select, or_
from fastapi import HTTPException
from app.api.dependencies.authorization.template_scope import require_template_user, template_owner_codes, require_template_owner, can_manage_template
from app.core import get_db
from app.services.scheduling.code_lookup import resolve_code
from app.core.constants import DBConstants
from app.schemas.shift import ShiftAction, ShiftTemplateCreate, ShiftTemplateResponse, ShiftTemplateUpdate
from app.services.scheduling.shift_template import ShiftTemplateService

router = APIRouter()


@router.post(
    "/",
    response_model=ShiftTemplateResponse,
    status_code=status.HTTP_201_CREATED,
)
@authen.employee
@simple_authorize.hr
def create_shift(
    payload: ShiftTemplateCreate,
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> ShiftTemplateResponse:
    require_template_user(actor)
    validate_template_groups(db,actor,payload)
    payload=payload.model_copy(update={'created_by':actor.employee_code})
    return ShiftTemplateService.create_shift(
        db=db,
        payload=payload,
    )


@router.get(
    "/",
    response_model=list[ShiftTemplateResponse],
    status_code=status.HTTP_200_OK,
)
@authen.employee
@simple_authorize.hr
def get_shifts(
    skip: int = Query(DBConstants.DEFAULT_PAGE_SKIP, ge=0),
    limit: int = Query(
        DBConstants.DEFAULT_PAGE_LIMIT,
        ge=1,
        le=DBConstants.MAX_PAGE_LIMIT,
    ),
    is_active: bool | None = Query(default=None),
    include_deleted: bool = Query(default=False),
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> list[ShiftTemplateResponse]:
    owners=template_owner_codes(db,actor,mode="hr")
    q=select(ShiftTemplate)
    if not include_deleted or owners is not None: q=q.where(ShiftTemplate.mark_flag.is_(False))
    if owners is not None: q=q.where(or_(ShiftTemplate.is_active.is_(True),ShiftTemplate.created_by.in_(owners)))
    if is_active is not None: q=q.where(ShiftTemplate.is_active.is_(is_active))
    return list(db.scalars(q.order_by(ShiftTemplate.shift_template_code).offset(skip).limit(limit)))



@router.get(
    "/{shift_id}",
    response_model=ShiftTemplateResponse,
    status_code=status.HTTP_200_OK,
)
@authen.employee
@simple_authorize.hr
def get_shift_by_id(
    shift_id: str = Path(...),
    include_deleted: bool = Query(default=False),
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> ShiftTemplateResponse:
    shift_id = resolve_code(db,"shift_template",shift_id)
    owners=template_owner_codes(db,actor,mode="hr")
    row=ShiftTemplateService.get_shift_by_id(db,shift_id,include_deleted=include_deleted and owners is None)
    if not row.is_active and not can_manage_template(db,actor,row.created_by,mode="hr"): raise HTTPException(404,'Shift not found')
    return row


@router.patch(
    "/{shift_id}",
    response_model=ShiftTemplateResponse,
    status_code=status.HTTP_200_OK,
)
@authen.employee
@simple_authorize.hr
def update_shift(
    payload: ShiftTemplateUpdate,
    shift_id: str = Path(...),
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> ShiftTemplateResponse:
    shift_id = resolve_code(db,"shift_template",shift_id)
    require_template_owner(db,actor,ShiftTemplateService.get_shift_by_id(db,shift_id).created_by,mode="hr")
    validate_template_groups(db,actor,payload)
    payload=payload.model_copy(update={'updated_by':actor.employee_code})
    return ShiftTemplateService.update_shift(
        db=db,
        shift_id=shift_id,
        payload=payload,
    )


@router.delete(
    "/{shift_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
@authen.employee
@simple_authorize.hr
def delete_shift(
    payload: ShiftAction,
    shift_id: str = Path(...),
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> Response:
    shift_id = resolve_code(db,"shift_template",shift_id)
    require_template_owner(db,actor,ShiftTemplateService.get_shift_by_id(db,shift_id).created_by,mode="hr")
    protect_reusable_references(db,shift_id)
    ShiftTemplateService.delete_shift(
        db=db,
        shift_id=shift_id,
        updated_by=actor.employee_code,
    )

    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch(
    "/{shift_id}/deactivate",
    response_model=ShiftTemplateResponse,
    status_code=status.HTTP_200_OK,
)
@authen.employee
@simple_authorize.hr
def deactivate_shift(
    payload: ShiftAction,
    shift_id: str = Path(...),
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> ShiftTemplateResponse:
    shift_id = resolve_code(db,"shift_template",shift_id)
    require_template_owner(db,actor,ShiftTemplateService.get_shift_by_id(db,shift_id).created_by,mode="hr")
    protect_reusable_references(db,shift_id)
    return ShiftTemplateService.deactivate_shift(
        db=db,
        shift_id=shift_id,
        updated_by=actor.employee_code,
    )


@router.patch(
    "/{shift_id}/activate",
    response_model=ShiftTemplateResponse,
    status_code=status.HTTP_200_OK,
)
@authen.employee
@simple_authorize.hr
def activate_shift(
    payload: ShiftAction,
    shift_id: str = Path(...),
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> ShiftTemplateResponse:
    shift_id = resolve_code(db,"shift_template",shift_id)
    require_template_owner(db,actor,ShiftTemplateService.get_shift_by_id(db,shift_id).created_by,mode="hr")
    return ShiftTemplateService.activate_shift(
        db=db,
        shift_id=shift_id,
        updated_by=actor.employee_code,
    )


def validate_template_groups(db,actor,payload):
    from app.api.endpoints.user_location_assignments import check_group
    for key in ('checkin_group_code','checkout_group_code'):
        code=getattr(payload,key,None)
        if code: check_group(db,actor,code,mode="hr")

def protect_reusable_references(db,code):
    for item in db.scalars(select(ScheduleDesignItem)):
        if (item.rule.get('shift_template_code') or item.rule.get('shift_code'))==code:
            raise HTTPException(409,'Shift template is referenced by a schedule template')
