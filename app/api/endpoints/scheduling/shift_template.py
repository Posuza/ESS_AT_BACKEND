from __future__ import annotations

from fastapi import APIRouter, Depends, Path, Query, Response, status
from sqlalchemy.orm import Session

from app.api.dependencies import authorize, require_hr_or_admin
from app.core import get_db
from app.services.scheduling.code_lookup import resolve_code
from app.core.constants import DBConstants
from app.schemas.shift import ShiftAction, ShiftTemplateCreate, ShiftTemplateResponse, ShiftTemplateUpdate
from app.services.scheduling.shift_template import ShiftTemplateService

router = APIRouter(dependencies=[Depends(require_hr_or_admin)])


@router.post(
    "/",
    response_model=ShiftTemplateResponse,
    status_code=status.HTTP_201_CREATED,
)
@authorize.hr
def create_shift(
    payload: ShiftTemplateCreate,
    db: Session = Depends(get_db),
) -> ShiftTemplateResponse:
    return ShiftTemplateService.create_shift(
        db=db,
        payload=payload,
    )


@router.get(
    "/",
    response_model=list[ShiftTemplateResponse],
    status_code=status.HTTP_200_OK,
)
@authorize.hr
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
) -> list[ShiftTemplateResponse]:
    return ShiftTemplateService.get_shifts(
        db=db,
        skip=skip,
        limit=limit,
        is_active=is_active,
        include_deleted=include_deleted,
    )


@router.get(
    "/{shift_id}",
    response_model=ShiftTemplateResponse,
    status_code=status.HTTP_200_OK,
)
@authorize.hr
def get_shift_by_id(
    shift_id: str = Path(...),
    include_deleted: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> ShiftTemplateResponse:
    shift_id = resolve_code(db,"shift_template",shift_id)
    return ShiftTemplateService.get_shift_by_id(
        db=db,
        shift_id=shift_id,
        include_deleted=include_deleted,
    )


@router.patch(
    "/{shift_id}",
    response_model=ShiftTemplateResponse,
    status_code=status.HTTP_200_OK,
)
@authorize.hr
def update_shift(
    payload: ShiftTemplateUpdate,
    shift_id: str = Path(...),
    db: Session = Depends(get_db),
) -> ShiftTemplateResponse:
    shift_id = resolve_code(db,"shift_template",shift_id)
    return ShiftTemplateService.update_shift(
        db=db,
        shift_id=shift_id,
        payload=payload,
    )


@router.delete(
    "/{shift_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
@authorize.hr
def delete_shift(
    payload: ShiftAction,
    shift_id: str = Path(...),
    db: Session = Depends(get_db),
) -> Response:
    shift_id = resolve_code(db,"shift_template",shift_id)
    ShiftTemplateService.delete_shift(
        db=db,
        shift_id=shift_id,
        updated_by=payload.updated_by,
    )

    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch(
    "/{shift_id}/deactivate",
    response_model=ShiftTemplateResponse,
    status_code=status.HTTP_200_OK,
)
@authorize.hr
def deactivate_shift(
    payload: ShiftAction,
    shift_id: str = Path(...),
    db: Session = Depends(get_db),
) -> ShiftTemplateResponse:
    shift_id = resolve_code(db,"shift_template",shift_id)
    return ShiftTemplateService.deactivate_shift(
        db=db,
        shift_id=shift_id,
        updated_by=payload.updated_by,
    )


@router.patch(
    "/{shift_id}/activate",
    response_model=ShiftTemplateResponse,
    status_code=status.HTTP_200_OK,
)
@authorize.hr
def activate_shift(
    payload: ShiftAction,
    shift_id: str = Path(...),
    db: Session = Depends(get_db),
) -> ShiftTemplateResponse:
    shift_id = resolve_code(db,"shift_template",shift_id)
    return ShiftTemplateService.activate_shift(
        db=db,
        shift_id=shift_id,
        updated_by=payload.updated_by,
    )
