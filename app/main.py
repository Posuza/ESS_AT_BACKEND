# backend/app/main.py

from __future__ import annotations

from contextlib import asynccontextmanager
from starlette.concurrency import run_in_threadpool
from app.core.audit_logger import drain_audit_queue

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.endpoints import api_router
from app.core import settings
from app.core.at_auditlog import AuditContextMiddleware
from app.core.db.error_handler import DatabaseErrorMiddleware
from app.models import (  # noqa: F401
    AuditLog,
    Department,
    EmployeePermission,
    Employees,
    NamePrefix,
    Position,
    ReportExportJob,
    Role,
    Route,
    SiteLocation,
    TimeRecord,
)


def parse_allowed_origins(origin_value: str | None) -> list[str]:
    if not origin_value:
        return []

    return [
        origin.strip()
        for origin in origin_value.split(",")
        if origin.strip()
    ]


@asynccontextmanager
async def lifespan(app: FastAPI):
    # ============================================================
    # ตาราง MySQL ถูกสร้างไว้แล้วโดยทีม
    # ดังนั้นไม่ต้องให้ backend create table เองตอน start
    #
    # ถ้าเปิดบรรทัดนี้ไว้ และ model มี ForeignKey ไปยังตารางที่ยังไม่มี
    # ใน SQLAlchemy metadata เช่น fields.field_id
    # อาจทำให้ startup error ได้
    # ============================================================

    # Base.metadata.create_all(bind=engine)

    if settings.AUTO_CREATE_ATTENDANCE_TABLES:
        if settings.APP_ENV.lower() != 'development':
            raise RuntimeError('Automatic attendance initialization is development-only')
        from app.core.database import engine
        from app.core.schema_init import initialize_attendance_tables
        initialize_attendance_tables(engine)

    try:
        yield
    finally:
        await run_in_threadpool(drain_audit_queue)


app = FastAPI(
    title=settings.APP_NAME,
    lifespan=lifespan,
)

allowed_origins = parse_allowed_origins(
    settings.FRONTEND_ORIGIN
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Inject audit context for endpoints
app.add_middleware(DatabaseErrorMiddleware)
# Audit wraps database error translation to observe the final HTTP status.
app.add_middleware(AuditContextMiddleware)


@app.exception_handler(HTTPException)
async def http_exception_handler(
    request: Request,
    exc: HTTPException,
):
    return JSONResponse(
        status_code=exc.status_code,
        headers=exc.headers,
        content={
            "detail": exc.detail,
        },
    )


# ============================================================
# Uploads
#
# โครงสร้าง:
#
# guts-ess/
# ├── backend/
# ├── frontend/
# └── uploads/
#     └── time_record/
#         └── YYYY/
#             └── MM/
#                 └── employee_code/
#                     └── time_record_id/
#                         ├── checkin/
#                         └── checkout/
#
# main.py อยู่ที่:
# backend/app/main.py
#
# parents[2] = project root
# ============================================================

UPLOAD_DIR = settings.media_storage_path

UPLOAD_DIR.mkdir(
    parents=True,
    exist_ok=True,
)

app.mount(
    "/uploads",
    StaticFiles(
        directory=str(UPLOAD_DIR),
    ),
    name="uploads",
)


@app.get("/")
def root() -> dict[str, str]:
    return {
        "message": f"{settings.APP_NAME} is running"
    }


@app.get("/health")
def health_check() -> dict[str, str]:
    return {
        "status": "ok"
    }


@app.get("/api/health")
def api_health_check() -> dict[str, str]:
    return {
        "status": "ok"
    }


app.include_router(
    api_router,
    prefix="/api",
)

# DEV_SIMULATION: REMOVE BEFORE PRODUCTION
from app.core.clock import simulation_enabled
if simulation_enabled():
    from app.core.dev_clock_api import router as dev_clock_router
    app.include_router(dev_clock_router, prefix="/api")
