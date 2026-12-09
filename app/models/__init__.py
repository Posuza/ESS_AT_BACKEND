# backend/app/models/__init__.py

from .action_registry import ActionRegistryRecord
from .action_log import ActionLogRecord
from .audit_logs import AuditLog
from .authority import AuthorityRecord
from .policy import PolicyRecord
from .policy_assignment import PolicyAssignmentRecord
from .attendance_schedule import AttendanceSchedule, AttendanceScheduleItem
from .departments import Department
from .divisions import Divisions
from .employee_permissions import EmployeePermission
from .employees import Employees
from .fields import Field
from .name_prefixs import NamePrefix
from .positions import Position
from .report_export_job import ReportExportJob
from .roles import Role
from .route import Route
from .sector import Sector
from .shift import Shift
from .shift_template import ShiftTemplate
from .site_location import SiteLocation
from .time_record import TimeRecord
from .time_checkout import TimeCheckout
from .zone import Zone

__all__ = [
    "ActionRegistryRecord",
    "AuditLog",
    "ActionLogRecord",
    "AuthorityRecord",
    "PolicyAssignmentRecord",
    "PolicyRecord",
    "AttendanceSchedule",
    "AttendanceScheduleItem",
    "Department",
    "Divisions",
    "EmployeePermission",
    "Employees",
    "Field",
    "NamePrefix",
    "Position",
    "ReportExportJob",
    "Role",
    "Route",
    "Sector",
    "Shift",
    "ShiftTemplate",
    "SiteLocation",
    "TimeRecord",
    "TimeCheckout",
    "Zone",
]

# Core tables used by reflected services must also be registered for DDL.
from . import attendance_tables  # noqa: F401,E402
from .work_readiness import WorkReadiness  # noqa: F401,E402
