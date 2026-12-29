"""Personal attendance rows backed by the current employee-shift tables."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from types import SimpleNamespace

from app.core.table_registry import get_table
from sqlalchemy import select, Table, MetaData
from sqlalchemy.orm import Session

from app.models.employees import Employees
from app.models.positions import Position
from app.models.site_location import SiteLocation
from app.models.time_record import TimeRecord
from app.services.attendance_report_status import attendance_flags
from app.services.scheduling.leave_records import report_leave
from app.services.attendance_window import recording_cutoff
from app.services.attendance_overtime import recorded_overtime_minutes
from app.services.scheduling.attendance_schedule import published_plans
from app.services.attendance_persistence import recorded_attendance_plan


def _stamp(value: object | None) -> datetime | None:
    return datetime.fromisoformat(str(value)) if value else None


def _clock(value: object | None) -> str | None:
    stamp = _stamp(value)
    return stamp.strftime("%H:%M") if stamp else None


def employee_shift_attendance_report(db: Session, employee: Employees, from_date: date, to_date: date) -> dict:
    shifts = []
    for offset in range((to_date-from_date).days+1):
        day = from_date+timedelta(days=offset)
        for plan in published_plans(db,employee.employee_code,day):
            data = dict(plan.snapshot or {})
            data.setdefault("work_mode",plan.work_mode)
            data.setdefault("grace_in_minutes",0)
            data.setdefault("grace_out_minutes",0)
            data.setdefault("checkin_open_at",None)
            data.setdefault("break_start_at",None)
            data.setdefault("break_end_at",None)
            shifts.append(data)
    punches = list(db.scalars(select(TimeRecord).where(
        TimeRecord.is_active == 1, TimeRecord.is_deleted == 0,
        TimeRecord.employee_code == employee.employee_code,
        TimeRecord.work_date >= from_date,
        TimeRecord.work_date <= to_date,
    )))
    # ESS_HR_CREATE_V1: deleted history reserves its shift; never offer recreation.
    reserved=set(db.scalars(select(TimeRecord.emp_shift_code).where(TimeRecord.employee_code==employee.employee_code,TimeRecord.work_date.between(from_date,to_date),TimeRecord.emp_shift_code.is_not(None))))
    local_now=datetime.now(ZoneInfo('Asia/Bangkok')).replace(tzinfo=None)
    by_shift = {record.emp_shift_code: record for record in punches if record.emp_shift_code}
    sites: dict[int, str | None] = {}

    def site_name(location_id: int | None, location_type: str | None) -> str | None:
        if location_id is None:
            return "สถานที่นอกระบบ" if location_type == "UNSPECIFIED" else None
        if location_id not in sites:
            site = db.get(SiteLocation, location_id)
            sites[location_id] = site.location_name if site else None
        return sites[location_id]

    position = db.get(Position, employee.position_id) if employee.position_id else None
    employee_name = f"{employee.first_name} {employee.last_name}".strip()
    rows = []
    linked = set()
    for shift in shifts + [None] * len(punches):
        if shift is None:
            remaining = next((record for record in punches if record.time_record_id not in linked), None)
            if remaining is None:
                break
            record = remaining
        else:
            record = by_shift.get(shift["emp_shift_code"])
        if record:
            linked.add(record.time_record_id)
            frozen = recorded_attendance_plan(db,record.time_record_code,record.employee_code,record.work_date,record.emp_shift_code)
            if frozen and frozen.snapshot:
                shift = dict(frozen.snapshot)
                shift.setdefault("work_mode",frozen.work_mode)
                shift.setdefault("grace_in_minutes",0)
                shift.setdefault("grace_out_minutes",0)
                shift.setdefault("checkin_open_at",None)
                shift.setdefault("break_start_at",None)
                shift.setdefault("break_end_at",None)
                shift.setdefault("shift_name",None)
                shift.setdefault("overtime_mode",None)
                shift.setdefault("overtime_start_at",None)
                shift.setdefault("overtime_end_at",None)
            else:
                shift = None
        if shift is None and record is None:
            continue
        day = date.fromisoformat(str(shift["work_date"])) if shift else record.work_date
        # ESS_ACTUAL_SHIFT_REPORT_CLEANUP_V1
        start = _stamp(shift["planned_start_at"]) if shift else (record.planned_start_at if record else None)
        end = _stamp(shift["planned_end_at"]) if shift else (record.planned_end_at if record else None)
        if shift and shift["shift_type"] in {"OFF", "HOLIDAY"}:
            start = start or _stamp(shift["break_start_at"])
            end = end or _stamp(shift["break_end_at"])
        shift_rules = SimpleNamespace(
            start_time=start.time(), end_time=end.time(), crosses_midnight=end.date() > start.date(),
            grace_in_minutes=shift["grace_in_minutes"] or 0,
            grace_out_minutes=shift["grace_out_minutes"] or 0,
        ) if shift and shift["shift_type"] == "WORK" and start and end else None
        day_type = shift["shift_type"] if shift else record.planned_day_type
        work_mode = (record.planned_work_mode if record else None) or (shift["work_mode"] if shift else None)
        leave = report_leave(db,shift)
        full_leave = bool(leave and leave.get("report_adjustment_codes") and not leave["expected_work_periods"] and not leave.get("adjustment_report_conflict"))
        flags, late, early = attendance_flags(
            work_date=day, shift=shift_rules,
            checkin=record.checkin if record else None,
            checkout=record.checkout if record else None,
            work_mode=work_mode,
            recording_closes_at=_stamp(shift.get("checkout_close_at")) if shift and day_type == "WORK" else None,
            expected_work_periods=leave["expected_work_periods"] if leave is not None else None,
        ) if day_type == "WORK" or record else ([], 0, 0)
        if record:
            status = "MISSING_CHECKIN" if not record.checkin else "OPEN" if not record.checkout else "RECORDED"
        elif full_leave:
            status = "OFF"  # Existing report status; leave fields distinguish it from a master off day.
        elif day_type in {"OFF", "HOLIDAY", "REST"}:
            status = day_type
        else:
            status = "MISSING_PUNCH" if "MISSING_PUNCH" in flags else "UPCOMING"
        overtime_mode = shift["overtime_mode"] if shift else None
        overtime_start = _stamp(shift["overtime_start_at"]) if shift else None
        overtime_end = _stamp(shift["overtime_end_at"]) if shift else None
        if record and record.planned_overtime_mode is not None:
            overtime_mode = record.planned_overtime_mode
            overtime_start = record.planned_overtime_start_at
            overtime_end = record.planned_overtime_end_at
        overtime_minutes = recorded_overtime_minutes(db,record,shift) if record else 0
        rows.append({
            "time_record_id": record.time_record_id if record else None,
            "can_create_attendance": bool(shift and not record and shift["shift_type"]=="WORK" and shift["emp_shift_code"] not in reserved and (eligible_at:=_stamp(shift["checkin_open_at"] or shift["planned_start_at"])) and eligible_at<=local_now),
            "employee_code": employee.employee_code,
            "employee_name": employee_name,
            "position_name": position.position_name if position else None,
            "work_date": day.isoformat(),
            "emp_shift_code": shift["emp_shift_code"] if shift else record.emp_shift_code,
            "shift_name": shift["shift_name"] if shift else None,
            "scheduled_start": _clock(start), "scheduled_end": _clock(end),
            "ot_schedule": f"{_clock(overtime_start)}–{_clock(overtime_end)}" if overtime_mode == "FIXED" and overtime_start and overtime_end else None,
            "overtime_mode": overtime_mode, "overtime_minutes": overtime_minutes,
            "day_type": "OFF" if full_leave and not record else day_type, "work_mode": work_mode,
            "schedule_note": None, **(leave or {}), "schedule_assign_id": None,
            "schedule_id": None, "schedule_name": None,
            "schedule_effective_from": None, "schedule_effective_to": None,
            "attendance_flags": flags if day_type == "WORK" or record else [],
            "late_minutes": late, "early_minutes": early,
            "checkin": record.checkin if record else None,
            "checkout": record.checkout if record else None,
            "hr_remark": record.hr_remark if record else None,
            "checkin_location_allowed": {"NORMAL": 1, "WRONG": 0}.get(record.checkin_location_status) if record else None,
            "checkin_location_status": record.checkin_location_status if record else None,
            "checkout_location_status": record.checkout_location_status if record else None,
            "checkout_location_allowed": {"NORMAL": 1, "WRONG": 0}.get(record.checkout_location_status) if record else None,
            "checkin_remark": record.checkin_remark if record else None,
            "checkout_remark": record.checkout_remark if record else None,
            "checkin_location_type": record.checkin_location_type if record else None,
            "checkin_location_assignment_code": record.checkin_location_assignment_code if record else None,
            "checkout_location_type": record.checkout_location_type if record else None,
            "checkout_location_assignment_code": record.checkout_location_assignment_code if record else None,
            "checkin_location_id": record.checkin_location_id if record else None,
            "checkout_location_id": record.checkout_location_id if record else None,
            "checkin_location_name": site_name(record.checkin_location_id, record.checkin_location_type) if record else None,
            "checkout_location_name": site_name(record.checkout_location_id, record.checkout_location_type) if record else None,
            "image_count": sum(bool(value) for value in (
                record.images_checkin_1, record.images_checkin_2, record.images_checkout_1, record.images_checkout_2,
            )) if record else 0,
            "status": status, "source": "ATTENDANCE" if record else "SCHEDULE",
            "_order": start.isoformat() if start else day.isoformat(),
        })
    rows.sort(key=lambda row: (row["_order"], row["emp_shift_code"] or ""), reverse=True)
    for row in rows:
        row.pop("_order")
    return {"actor": employee.employee_code, "records": rows[:500]}

# ESS_HR_METADATA_V1

# ESS_LOCATION_OT_V2

# ESS_HR_FULL_PAGE_PLAN_V1

# ESS_ATTENDANCE_RECORDING_V5

