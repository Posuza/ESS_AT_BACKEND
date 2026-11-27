from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from app.core import get_db, settings
from app.core.security.employee_status import is_employee_active
from app.models.employees import Employees
from app.models.roles import Role
from app.models.positions import Position
from app.models.audit_logs import AuditLog
from app.schemas.admin_catalog import AdminCatalogItem, AdminCatalogSection, AdminWorkspaceResponse
from app.schemas.positions import PositionManagementSettings, PositionResponse
from app.services.admin_catalog import get_admin_workspace_data, get_catalog_rows

router = APIRouter(prefix="/admin", tags=["admin"])


def require_admin(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> Employees:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Admin login required")

    try:
        payload = jwt.decode(
            authorization[7:].strip(),
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
        employee_code = payload.get("sub")
    except JWTError as error:
        raise HTTPException(status_code=401, detail="Invalid or expired session") from error

    if not isinstance(employee_code, str):
        raise HTTPException(status_code=401, detail="Invalid session")

    employee = db.get(Employees, employee_code)
    if employee is None or not is_employee_active(db, employee_code):
        raise HTTPException(status_code=401, detail="Inactive or missing account")

    role = db.get(Role, employee.role_id)
    if role is None or role.role_name.strip().lower() not in {"admin", "super admin"}:
        raise HTTPException(status_code=403, detail="Admin role required")

    return employee


@router.get("/catalog/{section}", response_model=list[AdminCatalogItem])
def get_catalog_section(
    section: AdminCatalogSection,
    db: Session = Depends(get_db),
    _current_admin: Employees = Depends(require_admin),
) -> list[dict]:
    return get_catalog_rows(db, section)


@router.get("/workspace", response_model=AdminWorkspaceResponse)
def get_admin_workspace(
    db: Session = Depends(get_db),
    current_admin: Employees = Depends(require_admin),
) -> dict:
    return get_admin_workspace_data(db, current_admin.employee_code)


@router.patch("/positions/{position_id}/management", response_model=PositionResponse)
def update_position_management(
    position_id: int,
    payload: PositionManagementSettings,
    request: Request,
    db: Session = Depends(get_db),
    admin: Employees = Depends(require_admin),
) -> Position:
    position = db.get(Position, position_id)
    if position is None:
        raise HTTPException(status_code=404, detail="Position not found")
    if payload.is_management and (payload.position_level == 0 or payload.management_scope is None):
        raise HTTPException(status_code=422, detail="Management positions require a positive level and scope")
    before = {
        "position_level": position.position_level,
        "is_management": position.is_management,
        "management_scope": position.management_scope,
    }
    position.position_level = payload.position_level
    position.is_management = payload.is_management
    position.management_scope = payload.management_scope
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
