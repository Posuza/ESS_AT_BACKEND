from app.schemas.audit_logs import (
    AuditLogBase,
    AuditLogCreate,
    AuditLogResponse,
)
from app.schemas.departments import (
    DepartmentBase,
    DepartmentCreate,
    DepartmentResponse,
    DepartmentUpdate,
)
from app.schemas.divisions import DivisionResponse
from app.schemas.employee_permissions import (
    EmployeePermissionBase,
    EmployeePermissionCreate,
    EmployeePermissionResponse,
    EmployeePermissionUpdate,
)
from app.schemas.employees import (
    EmployeeBase,
    EmployeeCreate,
    EmployeeResponse,
    EmployeesResponse,
    EmployeeUpdate,
)
from app.schemas.name_prefixs import (
    NamePrefixBase,
    NamePrefixCreate,
    NamePrefixResponse,
    NamePrefixUpdate,
)
from app.schemas.positions import (
    PositionBase,
    PositionCreate,
    PositionResponse,
    PositionUpdate,
)
from app.schemas.roles import (
    RoleBase,
    RoleCreate,
    RoleResponse,
    RoleUpdate,
)
from app.schemas.route import (
    RouteBase,
    RouteResponse,
)
from app.schemas.shift import (
    ShiftBase,
    ShiftCreate,
    ShiftResponse,
    ShiftUpdate,
)
from app.schemas.site_location import (
    SiteLocationBase,
    SiteLocationCreate,
    SiteLocationResponse,
    SiteLocationUpdate,
)
from app.schemas.time_record import (
    TimeRecordBase,
    TimeRecordCheckIn,
    TimeRecordCheckOut,
    TimeRecordListItemResponse,
    TimeRecordResponse,
)

# ============================================================
# Auth schemas ของระบบ Login ทีม
# ใช้ alias เพื่อไม่ให้ชื่อ EmployeeResponse ชนกับ employees.py
# ============================================================

try:
    from app.schemas.auth.auth import (
        EmployeeLogin,
        EmployeeRegister,
        EmployeeResponse as AuthEmployeeResponse,
        LoginResponse,
        LogoutResponse,
    )
except Exception:
    EmployeeLogin = None
    EmployeeRegister = None
    AuthEmployeeResponse = None
    LoginResponse = None
    LogoutResponse = None


__all__ = [
    "AuditLogBase",
    "AuditLogCreate",
    "AuditLogResponse",
    "DepartmentBase",
    "DepartmentCreate",
    "DepartmentUpdate",
    "DepartmentResponse",
    "DivisionResponse",
    "EmployeePermissionBase",
    "EmployeePermissionCreate",
    "EmployeePermissionUpdate",
    "EmployeePermissionResponse",
    "EmployeeBase",
    "EmployeeCreate",
    "EmployeeUpdate",
    "EmployeeResponse",
    "EmployeesResponse",
    "NamePrefixBase",
    "NamePrefixCreate",
    "NamePrefixUpdate",
    "NamePrefixResponse",
    "PositionBase",
    "PositionCreate",
    "PositionUpdate",
    "PositionResponse",
    "RoleBase",
    "RoleCreate",
    "RoleUpdate",
    "RoleResponse",
    "RouteBase",
    "RouteResponse",
    "ShiftBase",
    "ShiftCreate",
    "ShiftUpdate",
    "ShiftResponse",
    "SiteLocationBase",
    "SiteLocationCreate",
    "SiteLocationUpdate",
    "SiteLocationResponse",
    "TimeRecordBase",
    "TimeRecordCheckIn",
    "TimeRecordCheckOut",
    "TimeRecordListItemResponse",
    "TimeRecordResponse",
    "EmployeeLogin",
    "EmployeeRegister",
    "AuthEmployeeResponse",
    "LoginResponse",
    "LogoutResponse",
]
