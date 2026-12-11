from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.error_messages import INVALID_TIME_RECORD_UPDATE_DETAIL
from app.models.time_checkout import TimeCheckout
from app.models.time_record import TimeRecord
from app.schemas.time_record import TimeRecordCheckOut
from app.services.attendance_schedule import resolve_attendance_plan
from app.services.attendance_window import build_attendance_window, resolve_punch_time, build_plan_window
from app.services.attendance_window import build_recording_window
from app.services.session_attendance import record_plan
from app.services.image_storage import ImageStorageError, ImageStorageService
from app.services.time_record import TimeRecordService


class TimeCheckoutService:
    @staticmethod
    def append_checkout(db: Session, record: TimeRecord, payload: TimeRecordCheckOut) -> TimeRecord:
        """Append checkout history + update latest summary in one DB transaction.

        The parent TimeRecord is locked by TimeRecordService before calling here.
        """
        from app.core.code_sequences import writer_lock
        writer_lock(db)
        record = db.scalar(select(TimeRecord).where(
            TimeRecord.time_record_code == record.time_record_code
        ).with_for_update().execution_options(populate_existing=True))
        if record is None:
            raise HTTPException(404, "Attendance record not found")
        if record.employee_code != payload.updated_by:
            raise HTTPException(status_code=403, detail="Attendance belongs to another employee")
        if record.is_void:
            raise HTTPException(status_code=409, detail="Attendance record is cancelled; contact HR")
        if not record.checkin:
            raise HTTPException(status_code=409, detail="Check in once before checking out")
        if getattr(payload, "assignment_id", None) is not None:
            raise HTTPException(410, detail="Checkpoint attendance has been retired")

        # Multiple legacy rows may exist; never update a stale or unrelated row.
        latest = TimeRecordService._get_latest_attendance_time_record_by_employee_raw(
            db, record.employee_code, record.work_date,
        )
        if record.schedule_session_id is None and (latest is None or latest.time_record_id != record.time_record_id):
            raise HTTPException(status_code=409, detail="Refresh and use the latest attendance record")


        # At least one real photo for every new checkout, stored only once in the log.
        photo = payload.images_checkout_1 or payload.images_checkout_2
        if not photo:
            raise HTTPException(status_code=400, detail="Checkout requires one photo")

        plan = record_plan(db, record)
        shift_id = record.shift_id or TimeRecordService._attendance_shift_id(plan)
        TimeRecordService._validate_attendance_shift_window(
            db, shift_id, record.work_date, payload.checkout, "checkout", plan,
        )
        if record.schedule_session_id is None:
            TimeRecordService._validate_checkout_after_checkin(record, payload.checkout)
        window = build_recording_window(db, plan)
        server_now = datetime.now(ZoneInfo("Asia/Bangkok")).replace(tzinfo=None)
        if not window.checkout_open <= server_now <= window.checkout_close:
            raise HTTPException(status_code=403, detail="Checkout is outside the current shift window")
        # Reject immediate repeat submissions using the actual checkout events.
        # This is a debounce, not exact request-token idempotency.
        from datetime import timedelta
        recent = db.scalar(select(TimeCheckout.time_checkout_code).where(
            TimeCheckout.time_record_code == record.time_record_code,
            TimeCheckout.is_deleted == 0,
            TimeCheckout.created_at >= server_now - timedelta(seconds=10),
        ).limit(1).with_for_update())
        if recent is not None:
            raise HTTPException(409, "Checkout already recorded recently; refresh before retrying")
        new_time = resolve_punch_time(
            TimeRecordService._parse_check_time(payload.checkout, record.work_date),
            record.work_date, window.checkout_open, window.checkout_close,
            TimeRecordService._is_datetime_value(payload.checkout),
        )
        if new_time is None:
            raise HTTPException(status_code=400, detail="Checkout is outside assigned shift window")
        if record.schedule_session_id is not None:
            new_time = server_now
            previous_in = resolve_punch_time(TimeRecordService._parse_check_time(record.checkin, record.work_date), record.work_date, window.checkin_open, window.checkin_close, TimeRecordService._is_datetime_value(record.checkin))
            if previous_in is None or new_time < previous_in:
                raise HTTPException(400, detail="Checkout precedes the recorded check-in")
        if record.checkout:
            old_time = resolve_punch_time(
                TimeRecordService._parse_check_time(record.checkout, record.work_date),
                record.work_date, window.checkout_open, window.checkout_close,
                TimeRecordService._is_datetime_value(record.checkout),
            )
            if old_time is not None and new_time < old_time:
                raise HTTPException(status_code=409, detail="Checkout time cannot be earlier than the last checkout")

        from app.services.location_authorization import punch_location_type, require_outside_permission
        location_type = punch_location_type(db, record.employee_code, plan.checkout_location_type if plan else "SPECIFIED", payload.selected_location_id)
        if location_type == "UNSPECIFIED":
            require_outside_permission(db, record.employee_code)
            if not (payload.checkout_remark or plan.reason):
                raise HTTPException(status_code=400, detail="Unregistered checkout requires a reason")
            site = None
        elif plan and plan.work_mode == "WFH" and plan.checkout_location_id is None and location_type not in ("GROUP_ASSIGNMENT", "MULTI_GROUP_ASSIGNMENT"):
            raise HTTPException(status_code=403, detail="WFH checkout location is not configured")
        else:
            site = TimeRecordService._validate_plan_location(db, plan, "checkout", payload.current_latitude, payload.current_longitude, payload.selected_location_id)

        remark = (payload.checkout_remark or plan.reason) if location_type == "UNSPECIFIED" else payload.checkout_remark
        # ESS_GROUP_GATE_V1: existing photo/time/GPS checks remain mandatory.
        from app.services.attendance_group_gate import validate_group_location
        if location_type == "UNSPECIFIED":
            lat, lng = TimeRecordService._coerce_current_coordinates(payload.current_latitude, payload.current_longitude)
            if not (-90 <= lat <= 90 and -180 <= lng <= 180):
                raise HTTPException(400, detail="Invalid GPS coordinates")
            group_code = None
        else:
            group_code = validate_group_location(db, record.employee_code, record.work_date, site)
            if getattr(plan, 'checkout_location_type', None) in ('GROUP_ASSIGNMENT', 'MULTI_GROUP_ASSIGNMENT'):
                from app.services.attendance_group_gate import validate_selected_shift_location
                group_code = validate_selected_shift_location(db, plan, 'checkout', site)
        from app.services.attendance_group_gate import recorded_location_status
        from app.services.attendance_persistence import attendance_type
        row = TimeCheckout(
            time_record_id=record.time_record_id,
            employee_code=record.employee_code,
            work_date=record.work_date,
            checkout=new_time.isoformat(sep=" ",timespec="seconds") if record.schedule_session_id is not None else payload.checkout,
            checkout_location_type=attendance_type(location_type,group_code),
            # ESS_TEXT_STATUS_V1
            checkout_location_status=recorded_location_status(db, record.employee_code, record.work_date, site),
            checkout_location_assignment_code=group_code,
            checkout_location_id=site.location_id if site else None,
            checkout_lat=payload.current_latitude,
            checkout_lng=payload.current_longitude,
            gps_accuracy=payload.gps_accuracy,
            checkout_remark=remark,
            image_path=None,
            created_by=payload.updated_by,
        )
        image_path = None
        try:
            # ESS_HR_CREATE_V1
            from app.services.attendance_persistence import stage_checkout, apply_final_checkout, sync_attendance_lifecycle
            stage_checkout(db,row)
            image_path = ImageStorageService.save_checkout_log_image(
                image_base64=photo,
                work_date=record.work_date,
                employee_code=record.employee_code,
                time_record_id=record.time_record_id,
                checkout_record_id=row.id,
                sequence_no=db.scalar(select(func.count(TimeCheckout.id)).where(
                    TimeCheckout.time_record_id == record.time_record_id
                )),
            )
            row.image_path = image_path
            apply_final_checkout(record,row,payload.updated_by)
            sync_attendance_lifecycle(db,record.time_record_code)
            db.commit()
            db.refresh(record)
            return record
        except (IntegrityError, ImageStorageError) as exc:
            db.rollback()
            if image_path:
                TimeRecordService._cleanup_saved_images([image_path])
            raise HTTPException(status_code=409 if isinstance(exc, IntegrityError) else 400, detail=str(exc)) from exc
        except Exception:
            db.rollback()
            if image_path:
                TimeRecordService._cleanup_saved_images([image_path])
            raise

# ESS_GROUP_SHIFT_MODE_V1

# ESS_LOCATION_ACTIONS_V1

# ESS_NAMED_SHIFT_GROUP_V1

# ESS_ATTENDANCE_RECORDING_V5
