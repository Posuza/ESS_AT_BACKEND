# backend/app/models/__init__.py

from .action_registry import ActionRegistryRecord
from .action_log import ActionLogRecord
from .audit_logs import AuditLog
from .authority import AuthorityRecord
from .policy import PolicyRecord
from .policy_assignment import PolicyAssignmentRecord
from .departments import Department
from .divisions import Divisions
from .employee_permissions import EmployeePermission
from .employees import Employees
from .fields import Field
from .name_prefixs import NamePrefix
from .positions import Position
from .report_export_job import ReportExportJob
from .roles import Role
from .rbac import RbacCapabilityGroup, RbacPositionMapping
from .route import Route

from .site_location import SiteLocation
from .time_record import TimeRecord
from .time_checkout import TimeCheckout


__all__ = [
    "ActionRegistryRecord",
    "AuditLog",
    "ActionLogRecord",
    "AuthorityRecord",
    "PolicyAssignmentRecord",
    "PolicyRecord",
    "Department",
    "Divisions",
    "EmployeePermission",
    "Employees",
    "Field",
    "NamePrefix",
    "Position",
    "ReportExportJob",
    "Role",
    "RbacCapabilityGroup",
    "RbacPositionMapping",
    "Route",
    "SiteLocation",
    "TimeRecord",
    "TimeCheckout",
]

# Core tables used by reflected services must also be registered for DDL.
from . import attendance_tables  # noqa: F401,E402
from .work_readiness import WorkReadiness  # noqa: F401,E402

from . import group_scheduling  # noqa: F401,E402
