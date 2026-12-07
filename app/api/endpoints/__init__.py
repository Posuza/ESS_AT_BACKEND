from fastapi import APIRouter

from .attendance_records import router as attendance_records_router
from .attendance_readiness import router as attendance_readiness_router
from .team_schedules import router as team_schedules_router
from .scheduling import router as schedule_planning_router
from .attendance_approval_simulation import router as attendance_approval_simulation_router
from .attendance_time_simulation import router as attendance_time_simulation_router
from .audit_logs import router as audit_logs_router
from .auth import router as auth_router
from .admin.admin_auth import router as admin_auth_router
from .admin_workspace import router as admin_workspace_router
from .management_overview import router as management_overview_router
from .management_readiness import router as management_readiness_router
from .hr_workspace import router as hr_workspace_router
from .divisions import router as divisions_router
from .employees import router as employees_router
from .password import router as password_router
from .route import router as route_router
from .route_location_update_setting import router as route_location_update_setting_router
from .route_site_location import router as route_site_location_router
from .route_site_location_change import router as route_site_location_change_router
from .scheduling.shift import router as shift_router
from .scheduling.shift_template import router as shift_template_router
from .site_location import router as site_location_router
from .time_record import router as time_record_router

from .hr_attendance_corrections import router as hr_attendance_corrections_router

from .user_location_assignments import router as user_location_assignments_router
api_router = APIRouter()
api_router.include_router(user_location_assignments_router)
api_router.include_router(hr_attendance_corrections_router)

api_router.include_router(auth_router)
api_router.include_router(admin_auth_router)
api_router.include_router(admin_workspace_router)
api_router.include_router(attendance_records_router)
api_router.include_router(attendance_readiness_router)
api_router.include_router(team_schedules_router)
api_router.include_router(schedule_planning_router)
api_router.include_router(attendance_approval_simulation_router)
api_router.include_router(attendance_time_simulation_router)
api_router.include_router(management_overview_router)
api_router.include_router(management_readiness_router)
api_router.include_router(hr_workspace_router)
api_router.include_router(password_router)

api_router.include_router(
    audit_logs_router,
    prefix="/audit-logs",
    tags=["audit_logs"],
)

api_router.include_router(
    divisions_router,
    prefix="/divisions",
    tags=["divisions"],
)

api_router.include_router(
    employees_router,
    prefix="/employees",
    tags=["employees"],
)

api_router.include_router(
    route_router,
    prefix="/routes",
    tags=["routes"],
)

api_router.include_router(
    route_location_update_setting_router,
    prefix="/route-location-update-settings",
    tags=["route_location_update_settings"],
)

api_router.include_router(
    route_site_location_router,
    prefix="/route-site-locations",
    tags=["route_site_locations"],
)

api_router.include_router(
    route_site_location_change_router,
    prefix="/route-site-location-changes",
    tags=["route_site_location_changes"],
)

api_router.include_router(shift_template_router, prefix="/shift-templates", tags=["shift_templates"])

api_router.include_router(
    shift_router,
    prefix="/shifts",
    tags=["shifts"],
)

api_router.include_router(
    site_location_router,
    prefix="/site-locations",
    tags=["site_locations"],
)

api_router.include_router(
    time_record_router,
    prefix="/time-records",
    tags=["time_records"],
)
