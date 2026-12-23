# app/api/endpoints/time_record.py

from __future__ import annotations
from app.api.dependencies.employee import employee_required
from app.services.attendance_access import attendance_action
from app.core.at_auditlog import audit_event, dedicated_history
from app.core.registries.service import at_audit_message as audit_messages

from datetime import date, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy.orm import Session

from app.core import get_db
from app.core.constants import DBConstants
from app.core.error_messages import OPEN_TIME_RECORD_NOT_FOUND_DETAIL
from app.services.policy_runtime.runtime import (
    ActionDecision,
    decide_attendance_action,
    record_attendance_action,
)
from app.models.employees import Employees
from app.schemas.time_record import (
    TimeRecordCheckIn,
    TimeRecordCheckOut,
    TimeRecordListItemResponse,
    TimeRecordResponse,
)
from app.services.time_record import TimeRecordService
from app.services.attendance_schedule import resolve_attendance_plan
from app.services.attendance_window import build_attendance_window
from app.models.time_record import TimeRecord
from sqlalchemy import select

router = APIRouter(tags=["Time Records"])


def _require_owner(employee_code: str, current_employee: Employees) -> None:
    if employee_code != current_employee.employee_code:
        raise HTTPException(status_code=403, detail="Attendance belongs to another employee")


def _require_attendance_action(
    db: Session,
    employee: Employees,
    action_code: str,
    work_date: date,
    resource_id: str,
) -> ActionDecision:
    # Legacy: decision = decide_attendance_action(db, employee, action_code, work_date)
    decision = attendance_action(employee, action_code)
    # Legacy action-log write: record_attendance_action(db, decision, employee.employee_code, work_date, resource_id)
    if decision.result != "ALLOW":
        raise HTTPException(
            status_code=409 if decision.result == "REQUIRE_APPROVAL" else 403,
            detail=decision.reason,
        )
    return decision


def _record_failed_attendance_action(
    db: Session,
    decision: ActionDecision,
    employee: Employees,
    work_date: date,
    resource_id: str,
    error: HTTPException,
) -> None:
    db.rollback()
    # failed = ActionDecision(
    #     "DENY", str(error.detail), decision.action_code,
    #     decision.assignment_id, decision.policy_id, decision.authority_id,
    # )
    # record_attendance_action(db, failed, employee.employee_code, work_date, resource_id)
    # db.commit()
    # Request audit middleware records failures; do not write at_action_logs.


def _is_open_time_record_not_found(error: HTTPException) -> bool:
    """
    ใช้แยกกรณี:
    - ไม่พบรายการลงเวลาเข้างานที่ยังค้างอยู่ = สถานะปกติ ให้คืน 200 null
    - ไม่พบ employee / ไม่พบข้อมูลอื่น ๆ = ยังต้องปล่อยเป็น 404 ตามเดิม
    """
    return (
        error.status_code == status.HTTP_404_NOT_FOUND
        and error.detail == OPEN_TIME_RECORD_NOT_FOUND_DETAIL
    )


@router.get("/eligibility/{employee_code}")
@employee_required(parameter="current_employee")
def get_attendance_eligibility(
    employee_code: str,
    work_date: date = Query(...),
    db: Session = Depends(get_db),
    current_employee: Employees = None,
):
    """Read-only preflight; final POST/PATCH repeats validation."""
    _require_owner(employee_code, current_employee)
    now = datetime.now(ZoneInfo("Asia/Bangkok")).replace(tzinfo=None)
    from app.services.session_attendance import selected_plan
    from app.services.attendance_window import build_plan_window
    plan = selected_plan(db, employee_code, work_date, now=now)
    window_info = {"checkin": None, "checkout": None}
    allowed = {"checkin": False, "checkout": False}
    reasons = {"checkin": "", "checkout": ""}
    open_record = db.scalar(select(TimeRecord).where(
        TimeRecord.employee_code == employee_code,
        TimeRecord.work_date == work_date,
        TimeRecord.checkout.is_(None),
    ).order_by(TimeRecord.time_record_id.desc()).limit(1))
    for kind in ("checkin", "checkout"):
        # Legacy: decision = decide_attendance_action(db, current_employee, f"attendance.{kind}", work_date)
        decision = attendance_action(current_employee, f"attendance.{kind}")
        if decision.result != "ALLOW":
            reasons[kind] = "ต้องได้รับอนุมัติก่อน" if decision.result == "REQUIRE_APPROVAL" else "ไม่ได้รับอนุญาตตามนโยบายการลงเวลา"
            continue
        if plan is None or plan.shift_id is None or plan.day_type != "WORK":
            reasons[kind] = "ไม่มีตารางงานหรือกะงานที่อนุญาตสำหรับวันนี้"
            continue
        try:
            window = build_plan_window(db, plan)
        except HTTPException as exc:
            reasons[kind] = str(exc.detail)
            continue
        start, end = ((window.checkin_open, window.checkin_close) if kind == "checkin" else (window.checkout_open, window.checkout_close))
        window_info[kind] = {"start": start.isoformat(timespec="minutes"), "end": end.isoformat(timespec="minutes")}
        if not start <= now <= end:
            reasons[kind] = f"อยู่นอกช่วงเวลาที่อนุญาต ({start:%H:%M}–{end:%H:%M} น.)"
        else:
            allowed[kind] = True
    return {
        "employee_code": employee_code,
        "work_date": work_date.isoformat(),
        "server_time": now.isoformat(timespec="seconds"),
        "shift_id": plan.shift_id if plan else None,
        "can_checkin": allowed["checkin"],
        "can_checkout": allowed["checkout"],
        "checkin_reason": reasons["checkin"],
        "checkout_reason": reasons["checkout"],
        "checkin_window": window_info["checkin"],
        "checkout_window": window_info["checkout"],
    }


@router.post(
    "/checkout-event/{employee_code}",
    response_model=TimeRecordResponse,
    status_code=status.HTTP_201_CREATED,
)
@employee_required(parameter="current_employee")
@audit_event(audit_messages.AT_CHECKOUT)
def create_checkout_event(
    payload: TimeRecordCheckOut,
    employee_code: str,
    work_date: date = Query(...),
    db: Session = Depends(get_db),
    current_employee: Employees = None,
) -> TimeRecordResponse:
    """Record an extra checkout when no matching open attendance row exists."""
    if payload.assignment_id is not None:
        raise HTTPException(status_code=422, detail="Checkpoint checkout is not supported here")
    _require_owner(employee_code, current_employee)
    _require_owner(payload.updated_by, current_employee)
    resource_id = f"{employee_code}:{work_date}:checkout-event"
    decision = _require_attendance_action(
        db, current_employee, "attendance.checkout", work_date, resource_id,
    )
    try:
        # Do not steal an open check-in: normal PATCH closes the latest one.
        existing = TimeRecordService._get_open_attendance_time_record_by_employee_raw(
            db, employee_code, work_date,
        )
        if existing is not None:
            raise HTTPException(status_code=409, detail="Open attendance check-in exists; use normal checkout")
        return TimeRecordService.create_standalone_checkout(db, employee_code, work_date, payload)
    except HTTPException as error:
        _record_failed_attendance_action(
            db, decision, current_employee, work_date, resource_id, error,
        )
        raise


@router.post(
    "/",
    response_model=TimeRecordResponse,
    status_code=status.HTTP_201_CREATED,
)
@employee_required(parameter="current_employee")
@audit_event(audit_messages.AT_CHECKIN)
@dedicated_history
def create_time_record(
    payload: TimeRecordCheckIn,
    db: Session = Depends(get_db),
    current_employee: Employees = None,
) -> TimeRecordResponse:
    if payload.assignment_id is not None:
        raise HTTPException(status_code=422, detail="Checkpoint assignments are retired; use an attendance schedule")
    _require_owner(payload.employee_code, current_employee)
    _require_owner(payload.created_by, current_employee)
    resource_id = f"{current_employee.employee_code}:{payload.work_date}"
    decision = _require_attendance_action(
        db, current_employee, "attendance.checkin", payload.work_date, resource_id,
    )
    try:
        return TimeRecordService.create_time_record(db=db, payload=payload)
    except HTTPException as error:
        _record_failed_attendance_action(
            db, decision, current_employee, payload.work_date, resource_id, error,
        )
        raise


# =========================================================
# OPEN RECORD: ATTENDANCE
# ใช้กับเมนู "ลงเวลา เข้า-ออกงาน"
#
# ใช้ employee_code + work_date
# ไม่ใช้ shift_id แล้ว
#
# เชิงระบบ:
# - ถ้ามีรายการค้าง      => 200 + TimeRecordResponse
# - ถ้าไม่มีรายการค้าง  => 200 + null
# - ถ้า employee ไม่มีจริง => 404 ตามเดิม
# =========================================================
@router.get(
    "/open/attendance/{employee_code}",
    response_model=TimeRecordResponse | None,
    status_code=status.HTTP_200_OK,
)
@employee_required(parameter="current_employee")
def get_open_attendance_time_record_by_employee(
    employee_code: str = Path(
        ...,
        min_length=DBConstants.EMPLOYEE_CODE_LENGTH,
        max_length=DBConstants.EMPLOYEE_CODE_LENGTH,
    ),
    work_date: date = Query(
        ...,
        description="วันที่ปฏิบัติงานปัจจุบัน รูปแบบ YYYY-MM-DD",
    ),
    db: Session = Depends(get_db),
    current_employee: Employees = None,
) -> TimeRecordResponse | None:
    _require_owner(employee_code, current_employee)
    try:
        return TimeRecordService.get_open_attendance_time_record_by_employee(
            db=db,
            employee_code=employee_code,
            work_date=work_date,
        )
    except HTTPException as error:
        if _is_open_time_record_not_found(error):
            return None

        raise


# =========================================================
# BACKWARD COMPATIBILITY
# endpoint เดิม /open/{employee_code}
#
# ปรับให้รับแค่ work_date เหมือน /open/attendance
# ไม่ใช้ shift_id แล้ว
#
# เชิงระบบ:
# - ถ้ามีรายการค้าง      => 200 + TimeRecordResponse
# - ถ้าไม่มีรายการค้าง  => 200 + null
# - ถ้า employee ไม่มีจริง => 404 ตามเดิม
# =========================================================
@router.get(
    "/open/{employee_code}",
    response_model=TimeRecordResponse | None,
    status_code=status.HTTP_200_OK,
)
@employee_required(parameter="current_employee")
def get_open_time_record_by_employee(
    employee_code: str = Path(
        ...,
        min_length=DBConstants.EMPLOYEE_CODE_LENGTH,
        max_length=DBConstants.EMPLOYEE_CODE_LENGTH,
    ),
    work_date: date = Query(
        ...,
        description="วันที่ปฏิบัติงานปัจจุบัน รูปแบบ YYYY-MM-DD",
    ),
    db: Session = Depends(get_db),
    current_employee: Employees = None,
) -> TimeRecordResponse | None:
    _require_owner(employee_code, current_employee)
    try:
        return TimeRecordService.get_open_attendance_time_record_by_employee(
            db=db,
            employee_code=employee_code,
            work_date=work_date,
        )
    except HTTPException as error:
        if _is_open_time_record_not_found(error):
            return None

        raise


@router.get(
    "/list-items",
    response_model=list[TimeRecordListItemResponse],
    status_code=status.HTTP_200_OK,
)
@employee_required(parameter="current_employee")
def get_time_record_list_items(
    skip: int = Query(DBConstants.DEFAULT_PAGE_SKIP, ge=0),
    limit: int = Query(
        DBConstants.DEFAULT_PAGE_LIMIT,
        ge=1,
        le=DBConstants.MAX_PAGE_LIMIT,
    ),
    employee_code: str | None = Query(
        default=None,
        min_length=DBConstants.EMPLOYEE_CODE_LENGTH,
        max_length=DBConstants.EMPLOYEE_CODE_LENGTH,
    ),
    work_date: date | None = Query(
        default=None,
        description="กรองข้อมูลตามวันที่ปฏิบัติงาน (YYYY-MM-DD)",
    ),
    db: Session = Depends(get_db),
    current_employee: Employees = None,
) -> list[TimeRecordListItemResponse]:
    if employee_code is not None:
        _require_owner(employee_code, current_employee)
    return TimeRecordService.get_time_record_list_items(
        db=db,
        skip=skip,
        limit=limit,
        employee_code=current_employee.employee_code,
        work_date=work_date,
    )


@router.get(
    "/{time_record_id}",
    response_model=TimeRecordResponse,
    status_code=status.HTTP_200_OK,
)
@employee_required(parameter="current_employee")
def get_time_record_by_id(
    time_record_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    current_employee: Employees = None,
) -> TimeRecordResponse:
    record = TimeRecordService.get_time_record_by_id(
        db=db,
        time_record_id=time_record_id,
    )
    _require_owner(record.employee_code, current_employee)
    if record.is_void:
        raise HTTPException(status_code=404, detail="Active attendance record not found")
    return record


@router.get(
    "/",
    response_model=list[TimeRecordResponse],
    status_code=status.HTTP_200_OK,
)
@employee_required(parameter="current_employee")
def get_time_records(
    skip: int = Query(DBConstants.DEFAULT_PAGE_SKIP, ge=0),
    limit: int = Query(
        DBConstants.DEFAULT_PAGE_LIMIT,
        ge=1,
        le=DBConstants.MAX_PAGE_LIMIT,
    ),
    employee_code: str | None = Query(
        default=None,
        min_length=DBConstants.EMPLOYEE_CODE_LENGTH,
        max_length=DBConstants.EMPLOYEE_CODE_LENGTH,
    ),
    work_date: date | None = Query(
        default=None,
        description="กรองข้อมูลตามวันที่ปฏิบัติงาน (YYYY-MM-DD)",
    ),
    db: Session = Depends(get_db),
    current_employee: Employees = None,
) -> list[TimeRecordResponse]:
    if employee_code is not None:
        _require_owner(employee_code, current_employee)
    return TimeRecordService.get_time_records(
        db=db,
        skip=skip,
        limit=limit,
        employee_code=current_employee.employee_code,
        work_date=work_date,
    )


@router.patch(
    "/{time_record_id}",
    response_model=TimeRecordResponse,
    status_code=status.HTTP_200_OK,
)
@employee_required(parameter="current_employee")
@audit_event(audit_messages.AT_CHECKOUT)
@dedicated_history
def update_time_record(
    payload: TimeRecordCheckOut,
    time_record_id: int = Path(..., gt=0),
    db: Session = Depends(get_db),
    current_employee: Employees = None,
) -> TimeRecordResponse:
    if payload.assignment_id is not None:
        raise HTTPException(status_code=422, detail="Checkpoint assignments are retired; use attendance check-out")
    _require_owner(payload.updated_by, current_employee)
    record = TimeRecordService.get_time_record_by_id(db=db, time_record_id=time_record_id)
    _require_owner(record.employee_code, current_employee)
    resource_id = str(time_record_id)
    decision = _require_attendance_action(
        db, current_employee, "attendance.checkout", record.work_date, resource_id,
    )
    try:
        return TimeRecordService.update_time_record(
            db=db, time_record_id=time_record_id, payload=payload,
        )
    except HTTPException as error:
        _record_failed_attendance_action(
            db, decision, current_employee, record.work_date, resource_id, error,
        )
        raise
