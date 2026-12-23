from fastapi import APIRouter
from functools import wraps
import inspect
from app.api.dependencies.admin import admin_required
from app.api.dependencies.hr import hr_required
from app.api.dependencies.team import team_required

from .attendance_records import router as attendance_records_router
from .attendance_readiness import router as attendance_readiness_router
from .team_schedules import router as team_schedules_router
from .scheduling import router as schedule_planning_router
from .attendance_approval_simulation import router as attendance_approval_simulation_router
from .admin.attendance_time_simulation import router as attendance_time_simulation_router
from .admin.audit_logs import router as audit_logs_router
from .auth import router as auth_router
from .admin.admin_auth import router as admin_auth_router
from .admin_workspace import router as admin_workspace_router
from .management_overview import router as management_overview_router
from .management_readiness import router as management_readiness_router
from .hr_workspace import router as hr_workspace_router
from .management.divisions import router as divisions_router
from .management.employees import router as employees_router
from .user.password import router as password_router
from .management.route import router as route_router
from .site_location import router as site_location_router
from .time_record import router as time_record_router

from .hr_attendance_corrections import router as hr_attendance_corrections_router

from .user_location_assignments import router as user_location_assignments_router
api_router = APIRouter()
api_router.include_router(hr_attendance_corrections_router)

api_router.include_router(auth_router)
api_router.include_router(admin_auth_router)
api_router.include_router(admin_workspace_router)
api_router.include_router(attendance_records_router)
api_router.include_router(attendance_readiness_router)
api_router.include_router(team_schedules_router)
api_router.include_router(schedule_planning_router)
# api_router.include_router(attendance_approval_simulation_router)  # Legacy action-log simulations; isolated from core attendance.
# api_router.include_router(attendance_time_simulation_router)  # Legacy action-log simulations; isolated from core attendance.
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


# Only employee metadata reads are exposed outside management namespaces.
from fastapi.routing import APIRoute
employee_location_router = APIRouter()
for route in site_location_router.routes:
    if isinstance(route, APIRoute) and route.methods == {"GET"} and route.path in ("/", "/{location_id}"):
        def bind_employee(handler):
            signature = inspect.signature(handler)
            def endpoint(**kwargs):
                return handler(mode=None, **kwargs)
            endpoint.__annotations__ = {k: v for k, v in handler.__annotations__.items() if k != "mode"}
            endpoint.__signature__ = signature.replace(parameters=[p for p in signature.parameters.values() if p.name != "mode"])
            return endpoint
        employee_location_router.add_api_route(route.path, bind_employee(route.endpoint), methods=["GET"], response_model=route.response_model)
api_router.include_router(employee_location_router, prefix="/site-locations", tags=["site_locations"])

api_router.include_router(
    time_record_router,
    prefix="/time-records",
    tags=["time_records"],
)

# Bind each management endpoint to its own actor dependency and fixed scope.
def scoped_location_router(source, area, guard):
    scoped = APIRouter(prefix=source.prefix)
    for route in source.routes:
        if not isinstance(route, APIRoute):
            continue
        def bind(handler):
            signature = inspect.signature(handler)
            actor_name = "actor" if "actor" in signature.parameters else "_actor"
            def endpoint(**kwargs):
                return handler(mode=area, **kwargs)
            endpoint.__annotations__ = {k: v for k, v in handler.__annotations__.items() if k != 'mode'}
            endpoint.__signature__ = signature.replace(parameters=[
                param.replace(default=None) if param.name == actor_name else param
                for param in signature.parameters.values() if param.name != "mode"
            ])
            endpoint.__name__ = f"{area}_{handler.__name__}"
            return guard(parameter=actor_name)(endpoint)
        path = route.path.removeprefix(source.prefix)
        scoped.add_api_route(path, bind(route.endpoint), methods=list(route.methods),
                             response_model=route.response_model, status_code=route.status_code,
                             name=f"{area}_{route.name}", tags=route.tags)
    return scoped

for area, guard in (("admin", admin_required), ("hr", hr_required), ("team", team_required)):
    api_router.include_router(scoped_location_router(site_location_router, area, guard), prefix=f"/{area}/locations/site-locations", tags=["site_locations"])
    api_router.include_router(scoped_location_router(user_location_assignments_router, area, guard), prefix=f"/{area}/locations")
