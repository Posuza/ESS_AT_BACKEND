from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.api.dependencies import (
    authen,
    authorize,
    ROUTE_ACCESS,
    require_admin,
)
from app.core import get_db
from app.models.employees import Employees
from app.models.positions import Position
from app.models.audit_logs import AuditLog
from app.schemas.admin_catalog import AdminCatalogItem, AdminCatalogSection, AdminWorkspaceResponse
from app.schemas.positions import PositionManagementSettings, PositionResponse
from app.services.admin_catalog import get_admin_workspace_data, get_catalog_rows

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=ROUTE_ACCESS["admin"])


@router.get("/catalog/{section}", response_model=list[AdminCatalogItem])
@authen.employee(parameter="_current_admin")
@authorize.admin
def get_catalog_section(
    section: AdminCatalogSection,
    db: Session = Depends(get_db),
    _current_admin: Employees = None,
) -> list[dict]:
    return get_catalog_rows(db, section)


@router.get("/workspace", response_model=AdminWorkspaceResponse)
@authen.employee(parameter="current_admin")
@authorize.admin
def get_admin_workspace(
    db: Session = Depends(get_db),
    current_admin: Employees = None,
) -> dict:
    return get_admin_workspace_data(db, current_admin.employee_code)


@router.patch("/positions/{position_id}/management", response_model=PositionResponse)
@authen.employee(parameter="admin")
@authorize.admin
def update_position_management(
    position_id: int,
    payload: PositionManagementSettings,
    request: Request,
    db: Session = Depends(get_db),
    admin: Employees = None,
) -> Position:
    position = db.get(Position, position_id)
    if position is None:
        raise HTTPException(status_code=404, detail="Position not found")
    from app.api.dependencies.authorization.management_scope import TEAM_MANAGEMENT_POSITION_IDS
    if payload.is_management and (position_id not in TEAM_MANAGEMENT_POSITION_IDS or payload.management_scope in {None, "NONE"}):
        raise HTTPException(status_code=422, detail="Approved management positions require an enabled scope")
    before = {
        "position_level": position.position_level,
        "is_management": position.is_management,
        "management_scope": position.management_scope,
    }
    position.position_level = payload.position_level
    position.is_management = payload.is_management
    position.management_scope = payload.management_scope if payload.is_management else "NONE"
    db.add(AuditLog(
        employee_code=admin.employee_code,
        user_name=admin.employee_code,
        ip_address=request.client.host if request.client else "unknown",
        action=json.dumps({
            "type": "position_management_update",
            "position_id": position_id,
            "before": before,
            "after": payload.model_dump(),
        }, ensure_ascii=False),
    ))
    db.commit()
    db.refresh(position)
    return position
