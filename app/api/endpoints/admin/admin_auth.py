"""Role-specific administrator login routes."""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.api.endpoints.auth import employee_login
from app.core.db.engine import get_db
from app.models.roles import Role
from app.schemas.auth.auth import EmployeeLogin, LoginResponse
from app.services.auth.auth import employee_auth_service

router = APIRouter(prefix="/auth", tags=["admin_auth"])


@router.post("/admin/login", response_model=LoginResponse)
async def admin_login(
    request: Request, credentials: EmployeeLogin, db: Session = Depends(get_db)
):
    employee = employee_auth_service.authenticate_employee(
        db=db, employee_code=credentials.employee_code, password=credentials.password,
    )
    role = db.get(Role, employee.role_id)
    if role is None or role.role_name.strip().lower() != "admin":
        raise HTTPException(status_code=403, detail="Admin role required")
    return await employee_login(request, credentials, db)


@router.post("/super-admin/login", response_model=LoginResponse)
async def super_admin_login(
    request: Request, credentials: EmployeeLogin, db: Session = Depends(get_db)
):
    employee = employee_auth_service.authenticate_employee(
        db=db, employee_code=credentials.employee_code, password=credentials.password,
    )
    role = db.get(Role, employee.role_id)
    if role is None or role.role_name.strip().lower() != "super admin":
        raise HTTPException(status_code=403, detail="Super Admin role required")
    return await employee_login(request, credentials, db)
