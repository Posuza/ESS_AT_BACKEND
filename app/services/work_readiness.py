"""Append-only per-work-date readiness history in Bangkok time."""
from __future__ import annotations
from app.core.clock import business_now

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from app.models.time_record import TimeRecord
from app.models.work_readiness import WorkReadiness
from app.services.attendance_schedule import AttendancePlan, resolve_attendance_plan
from app.services.attendance_window import build_attendance_window, build_plan_window
from app.services.attendance_window import build_recording_window
from app.services.session_attendance import selected_plan

BANGKOK = ZoneInfo("Asia/Bangkok")


def bangkok_now() -> datetime:
    # DEV_SIMULATION: REMOVE BEFORE PRODUCTION — ORIGINAL: return datetime.now(BANGKOK)
    return business_now().replace(tzinfo=BANGKOK)


def _local_naive(value: datetime) -> datetime:
    if value.tzinfo is not None:
        value = value.astimezone(BANGKOK)
    return value.replace(tzinfo=None)


def _to_iso(value: datetime | None) -> str | None:
    return value.replace(tzinfo=BANGKOK).isoformat(timespec="seconds") if value else None


def _active_night_plan(db: Session, employee_code: str, now: datetime) -> AttendancePlan | None:
    """Preserve an overnight shift's original work date until it ends."""
    prior_date = now.date() - timedelta(days=1)
    from app.services.attendance_schedule import published_plans
    for plan in published_plans(db, employee_code, prior_date):
        if plan.day_type != "WORK" or plan.shift_id is None:
            continue
        try:
            window = build_recording_window(db, plan)
        except HTTPException:
            continue
        if window.start <= now <= window.checkout_close and window.end.date() > prior_date:
            return plan
    return None


def _work_date(db: Session, employee_code: str, now: datetime) -> date:
    night = _active_night_plan(db, employee_code, now)
    if night:
        return night.work_date
    # Preserve a 06:00 Bangkok business-day boundary. Employees whose
    # scheduled morning check-in opens early (e.g. 05:00) can acknowledge today.
    if now.time() < time(6, 0):
        today = resolve_attendance_plan(db, employee_code, now.date())
        if today and today.day_type == "WORK" and today.shift_id is not None:
            try:
                window = build_plan_window(db, today)
            except HTTPException as exc:
                if exc.status_code != 409 or (today.snapshot or {}).get("attendance_rules_configured") is not False:
                    raise
            else:
                if window.checkin_open <= now <= window.checkin_close:
                    return today.work_date
        return now.date() - timedelta(days=1)
    return now.date()


def _find(db: Session, employee_code: str, work_date: date, session_id: str | None = None) -> WorkReadiness | None:
    return db.scalar(select(WorkReadiness).where(
        WorkReadiness.employee_code == employee_code,
        WorkReadiness.work_date == work_date,
        WorkReadiness.schedule_session_id == session_id,
    ).order_by(func.length(WorkReadiness.readiness_id).desc(), WorkReadiness.readiness_id.desc()).limit(1))


def _window_permissions(db, plan, current):
    result = {"checkin_window_open": False, "checkout_window_open": False, "readiness_window_open": False}
    if not plan or plan.day_type != "WORK" or plan.shift_id is None:
        return result
    try:
        window = build_recording_window(db, plan)
    except HTTPException:
        return result
    result["checkin_window_open"] = window.checkin_open <= current <= window.checkin_close
    result["checkout_window_open"] = window.checkout_open <= current <= window.checkout_close
    result["readiness_window_open"] = result["checkin_window_open"]
    return result


def readiness_status(db: Session, employee_code: str, *, now: datetime | None = None, work_date: date | None = None, session_id: str | None = None) -> dict:
    current = _local_naive(now or bangkok_now())
    plan = selected_plan(db, employee_code, work_date, session_id, current)
    work_date = plan.work_date if plan and plan.schedule_session_id is not None else (work_date or _work_date(db, employee_code, current))
    session_id = plan.schedule_session_id if plan else None
    row = _find(db, employee_code, work_date, session_id) if plan and plan.day_type == "WORK" else None
    status = row.status if row and plan and plan.day_type == "WORK" else "NONE"
    return {
        **_window_permissions(db, plan, current),
        "ready": status == "READY",
        "schedule_session_id": session_id,
        "day_code": plan.snapshot.get("day_code") if plan and plan.snapshot else None,
        "emp_shift_code": session_id,
        "day_item_code": session_id,
        "day_item_version": plan.snapshot.get("session_version") if plan and plan.snapshot else None,
        "status": status,
        "work_date": work_date.isoformat(),
        "readiness_id": row.readiness_id if row else None,
        "readiness_code": row.readiness_code if row else None,
        "remark": row.remark if row else None,
        "created_at": _to_iso(row.created_at) if row else None,
        "created_by": row.created_by if row else None,
        "updated_at": _to_iso(row.updated_at) if row else None,
        "server_time": _to_iso(current),
    }


def is_ready_for_work_date(db: Session, employee_code: str, work_date: date, *, now: datetime | None = None, session_id: str | None = None) -> bool:
    """Only the latest READY submission for the work date authorizes check-in."""
    row = _find(db, employee_code, work_date, session_id)
    return row is not None and row.status == "READY"


def set_readiness(
    db: Session,
    employee_code: str,
    *,
    status: str = "READY",
    remark: str | None = None,
    now: datetime | None = None,
    work_date: date | None = None,
    session_id: str | None = None,
) -> dict:
    if status not in ("READY", "NOT_READY"):
        raise HTTPException(status_code=422, detail="Invalid readiness status")
    cleaned = remark.strip() if remark else None
    if cleaned and len(cleaned) > 500:
        raise HTTPException(status_code=422, detail="Remark is too long (max 500 characters)")
    current = _local_naive(now or bangkok_now())
    from app.core.code_sequences import writer_lock
    writer_lock(db)
    plan = selected_plan(db, employee_code, work_date, session_id, current)
    if not plan or plan.schedule_session_id is None:
        work_date = work_date or _work_date(db, employee_code, current)
        plan = resolve_attendance_plan(db, employee_code, work_date)
    else:
        work_date = plan.work_date
    session_id = plan.schedule_session_id if plan else None

    if plan is None or plan.day_type != "WORK" or plan.shift_id is None:
        raise HTTPException(status_code=409, detail="วันนี้ไม่มีตารางกะทำงานสำหรับยืนยันความพร้อม")
    window = build_recording_window(db, plan)
    if not _window_permissions(db, plan, current)["readiness_window_open"]:
        raise HTTPException(status_code=403, detail=f"แจ้งความพร้อมได้เฉพาะช่วง {window.checkin_open:%d/%m %H:%M} – {window.checkin_close:%d/%m %H:%M} น.")

    # Do not reverse to NOT_READY after a real check-in has been recorded.
    if status == "NOT_READY" and db.scalar(select(TimeRecord.time_record_id).where(
        TimeRecord.employee_code == employee_code,
        TimeRecord.work_date == work_date,
        TimeRecord.schedule_session_id == session_id,
        TimeRecord.checkin.is_not(None),
    ).limit(1)) is not None:
        raise HTTPException(status_code=409, detail="ลงเวลาเข้างานแล้ว ไม่สามารถเปลี่ยนเป็นไม่พร้อมได้")

    db.add(WorkReadiness(
        employee_code=employee_code,
        work_date=work_date,
        status=status,
        emp_shift_code=session_id,
        remark=cleaned if status == "NOT_READY" else None,
        created_at=current,
        created_by=employee_code,
    ))
    from app.services.attendance_persistence import mark_group_schedule_used
    try:
        mark_group_schedule_used(db, plan.snapshot or {}, employee_code)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return readiness_status(db, employee_code, now=current, work_date=work_date, session_id=session_id)


def mark_ready(db: Session, employee_code: str, *, now: datetime | None = None) -> dict:
    """Compatibility wrapper for existing callers."""
    return set_readiness(db, employee_code, status="READY", now=now)

# ESS_ATTENDANCE_WINDOW_CONTROLS_V1

# ESS_ATTENDANCE_RECORDING_V5
