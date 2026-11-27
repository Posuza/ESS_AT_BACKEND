import json
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.endpoints.user import user_auth as auth_endpoint
from app.core import get_db as core_get_db
from app.core.db.engine import get_db as wrapped_get_db
from app.core.security.security import create_access_token
from app.main import app
from app.services.time_record import TimeRecordService


class TestDemoManagement(TestCase):
    def setUp(self):
        self.temporary_directory = TemporaryDirectory()
        database_path = Path(self.temporary_directory.name) / "demo.db"
        source = Path(__file__).resolve().parents[2] / "database" / "guts_ess_dev.db"
        with sqlite3.connect(source) as original, sqlite3.connect(database_path) as target:
            original.backup(target)
            # Historical demo punch cases use the original fictional Office A point.
            target.execute(
                "UPDATE at_site_location SET latitude=?, longitude=? WHERE location_id=901",
                (13.756331, 100.501762),
            )
        self.engine = create_engine(f"sqlite:///{database_path}")
        self.sessions = sessionmaker(bind=self.engine)

        def override_database():
            with self.sessions() as session:
                yield session

        app.dependency_overrides[core_get_db] = override_database
        app.dependency_overrides[wrapped_get_db] = override_database
        self.audit_patch = patch.object(auth_endpoint.audit, "action")
        self.audit_patch.start()
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close()
        self.audit_patch.stop()
        app.dependency_overrides.clear()
        self.engine.dispose()
        self.temporary_directory.cleanup()

    def _headers(self, employee_code):
        response = self.client.post(
            "/api/auth/login", json={"employee_code": employee_code, "password": "Demo01"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    def test_attendance_context_exposes_grace_for_untime_reason_prompt(self):
        headers = {"Authorization": f"Bearer {create_access_token('680708')}"}
        response = self.client.get("/api/attendance/context?work_date=2026-11-10", headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["status"], "WORK")
        with sqlite3.connect(self.engine.url.database) as database:
            expected = database.execute(
                "SELECT grace_in_minutes, grace_out_minutes FROM at_shifts WHERE shift_id=?",
                (result["shift_id"],),
            ).fetchone()
        self.assertEqual((result["grace_in_minutes"], result["grace_out_minutes"]), tuple(value or 0 for value in expected))

    def test_active_attendance_eligibility_route_uses_employee_schedule(self):
        headers = {"Authorization": f"Bearer {create_access_token('DHR001')}"}
        response = self.client.get(
            "/api/time-records/eligibility/DHR001?work_date=2026-11-06", headers=headers,
        )
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["employee_code"], "DHR001")
        self.assertEqual(result["work_date"], "2026-11-06")
        self.assertEqual(result["shift_id"], 101)
        self.assertIsInstance(result["can_checkin"], bool)
        self.assertIsInstance(result["can_checkout"], bool)
        forbidden = self.client.get(
            "/api/time-records/eligibility/DUS001?work_date=2026-11-06", headers=headers,
        )
        self.assertEqual(forbidden.status_code, 403, forbidden.text)

    def test_late_demo_worker_can_check_in_and_out_in_evening(self):
        headers = {"Authorization": f"Bearer {create_access_token('DHR001')}"}
        with patch("app.api.endpoints.time_record.datetime") as clock:
            clock.now.return_value = datetime(2026, 11, 6, 18, 0)
            response = self.client.get(
                "/api/time-records/eligibility/DHR001?work_date=2026-11-06", headers=headers,
            )
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertTrue(result["can_checkin"])
        self.assertEqual(result["checkin_window"]["end"], "2026-11-06T23:59")
        self.assertFalse(result["can_checkout"])
        with self.sessions() as database:
            TimeRecordService._validate_attendance_shift_window(
                database, 101, date(2026, 11, 6), "2026-11-06 18:00:00", "checkin",
            )
            TimeRecordService._validate_attendance_shift_window(
                database, 101, date(2026, 11, 6), "2026-11-06 20:00:00", "checkout",
            )

    def test_live_attendance_report_marks_actual_late_punch(self):
        headers = {"Authorization": f"Bearer {create_access_token('DHR001')}"}
        response = self.client.get(
            "/api/attendance/personal/records?from_date=2026-11-03&to_date=2026-11-03",
            headers=headers,
        )
        self.assertEqual(response.status_code, 200, response.text)
        record = next(row for row in response.json()["records"] if row["time_record_id"] == 880025)
        self.assertIn("LATE", record["attendance_flags"])
        self.assertGreater(record["late_minutes"], 0)

    def test_personal_report_lists_effective_schedule_days_and_existing_punches(self):
        headers = {"Authorization": f"Bearer {create_access_token('DHR001')}"}
        october = self.client.get("/api/attendance/personal/records?from_date=2026-10-19&to_date=2026-10-31", headers=headers)
        self.assertEqual(october.status_code, 200, october.text)
        october_days = {day["work_date"]: day for day in october.json()["records"]}
        self.assertEqual(october_days["2026-10-19"]["time_record_id"], 3)
        self.assertNotIn("2026-10-20", october_days)
        self.assertEqual(october_days["2026-10-29"]["source"], "SCHEDULE")
        self.assertEqual(october_days["2026-10-29"]["scheduled_start"], "08:00")

        november = self.client.get("/api/attendance/personal/records?from_date=2026-11-01&to_date=2026-11-30", headers=headers)
        self.assertEqual(november.status_code, 200, november.text)
        november_days = {day["work_date"]: day for day in november.json()["records"]}
        self.assertEqual(len(november_days), 30)
        self.assertEqual(november_days["2026-11-01"]["status"], "OFF")
        self.assertEqual(november_days["2026-11-07"]["status"], "OFF")
        self.assertEqual(november_days["2026-11-14"]["scheduled_start"], "08:00")
        self.assertEqual(november_days["2026-11-14"]["scheduled_end"], "17:00")
        self.assertEqual(november_days["2026-11-06"]["time_record_id"], 880026)
        self.assertEqual(november_days["2026-11-02"]["scheduled_end"], "12:00")

        january = self.client.get("/api/attendance/personal/records?from_date=2027-01-01&to_date=2027-01-31", headers=headers)
        self.assertEqual(january.status_code, 200, january.text)
        january_days = {day["work_date"]: day for day in january.json()["records"]}
        self.assertEqual((january_days["2027-01-30"]["scheduled_start"], january_days["2027-01-30"]["scheduled_end"]), ("08:00", "12:00"))

    def test_personal_report_applies_approved_override(self):
        headers = {"Authorization": f"Bearer {create_access_token('DHR001')}"}
        with sqlite3.connect(self.engine.url.database) as database:
            database.execute("""
                INSERT INTO at_schedule_override (
                    override_id, schedule_assign_id, work_date, target_scope, target_id,
                    day_type, shift_id, work_mode, planned_start_time, planned_end_time,
                    reason, approval_status, requested_by, approved_by, approved_at
                ) VALUES (990001, 890020, '2026-11-07', 'EMPLOYEE', 'DHR001',
                          'WORK', 103, 'ONSITE', '09:00', '12:00',
                          'Special Saturday', 'APPROVED', 'DHR001', 'DAD001', CURRENT_TIMESTAMP)
            """)
        response = self.client.get("/api/attendance/personal/records?from_date=2026-11-07&to_date=2026-11-07", headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        day = response.json()["records"][0]
        self.assertEqual(day["day_type"], "WORK")
        self.assertEqual((day["scheduled_start"], day["scheduled_end"]), ("09:00", "12:00"))
        self.assertEqual(day["schedule_note"], "Special Saturday")
        self.assertEqual(self.client.get("/api/attendance/personal/records?from_date=2026-11-07&to_date=2026-11-07").status_code, 401)

    def test_admin_catalog_separates_action_policy_scope_and_recipient(self):
        headers = {"Authorization": f"Bearer {create_access_token('ADM001')}"}
        sections = {}
        for section in ("action-registry", "policies", "authorities", "assignments"):
            response = self.client.get(f"/api/admin/catalog/{section}", headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            sections[section] = response.json()
        action = next(row for row in sections["action-registry"] if row["action_code"] == "attendance.checkin")
        self.assertEqual(action["operation"], "checkin")
        self.assertNotIn("action_json", action)
        policy = next(row for row in sections["policies"] if row["policy_code"] == "DEMO-SELF-ATTENDANCE")
        self.assertIn("attendance.checkin", policy["allowed_actions"])
        self.assertNotIn("rules_json", policy)
        authority = next(row for row in sections["authorities"] if row["auth_id"] == "SIM-DIV10-REVIEW")
        self.assertEqual(authority["auth_scope"], "DIVISION")
        self.assertIn("(10)", authority["scope_targets"])
        assignment = next(row for row in sections["assignments"] if row["assignment_id"] == "SIM-DIV10-570307")
        self.assertEqual(assignment["subject_id"], "570307")
        self.assertTrue(assignment["subject_name"])
        self.assertEqual(assignment["auth_scope"], "DIVISION")

    def test_schedule_override_appears_in_workspace_after_creation(self):
        headers = {"Authorization": f"Bearer {create_access_token('ADM001')}"}
        initial = self.client.get("/api/hr/workspace", headers=headers)
        self.assertEqual(initial.status_code, 200, initial.text)
        self.assertIn("overrides", initial.json())
        assignment = next(row for row in initial.json()["assignments"] if row["is_active"])
        requested = self.client.post("/api/attendance-schedules/overrides", headers=headers, json={
            "schedule_assign_id": assignment["id"],
            "work_date": assignment["from"],
            "day_type": "OFF",
            "reason": "Demo one-day schedule exception",
        })
        self.assertEqual(requested.status_code, 201, requested.text)
        override_id = requested.json()["override_id"]
        listed = self.client.get("/api/hr/workspace", headers=headers)
        self.assertEqual(listed.status_code, 200, listed.text)
        record = next(row for row in listed.json()["overrides"] if row["id"] == override_id)
        self.assertEqual(record["schedule_assign_id"], assignment["id"])
        self.assertEqual(record["work_date"], assignment["from"])
        self.assertEqual(record["day_type"], "OFF")
        self.assertEqual(record["approval_status"], "PENDING_APPROVAL")
        approved = self.client.patch(
            f"/api/attendance-schedules/overrides/{override_id}/approval",
            headers=headers, json={"approval_status": "APPROVED"},
        )
        self.assertEqual(approved.status_code, 200, approved.text)
        refreshed = self.client.get("/api/hr/workspace", headers=headers)
        record = next(row for row in refreshed.json()["overrides"] if row["id"] == override_id)
        self.assertEqual(record["approval_status"], "APPROVED")
        self.assertEqual(record["approved_by"], "ADM001")
        edited_payload = {
            "schedule_assign_id": assignment["id"], "work_date": assignment["from"],
            "day_type": "OFF", "priority": 0,
            "reason": "Demo revised one-day exception", "approval_status": "APPROVED",
        }
        unsafe_edit = self.client.patch(
            f"/api/attendance-schedules/overrides/{override_id}", headers=headers, json=edited_payload,
        )
        self.assertEqual(unsafe_edit.status_code, 409, unsafe_edit.text)
        edited_payload["approval_status"] = "PENDING_APPROVAL"
        edited = self.client.patch(
            f"/api/attendance-schedules/overrides/{override_id}", headers=headers, json=edited_payload,
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        refreshed = self.client.get("/api/hr/workspace", headers=headers)
        record = next(row for row in refreshed.json()["overrides"] if row["id"] == override_id)
        self.assertEqual(record["reason"], edited_payload["reason"])
        self.assertEqual(record["approval_status"], "PENDING_APPROVAL")
        self.assertIsNone(record["approved_by"])
        edited_payload["approval_status"] = "APPROVED"
        reapproved = self.client.patch(
            f"/api/attendance-schedules/overrides/{override_id}", headers=headers, json=edited_payload,
        )
        self.assertEqual(reapproved.status_code, 200, reapproved.text)
        deleted = self.client.delete(f"/api/attendance-schedules/overrides/{override_id}", headers=headers)
        self.assertEqual(deleted.status_code, 200, deleted.text)
        refreshed = self.client.get("/api/hr/workspace", headers=headers)
        self.assertFalse(any(row["id"] == override_id for row in refreshed.json()["overrides"]))
        with sqlite3.connect(self.engine.url.database) as database:
            self.assertEqual(database.execute(
                "SELECT is_active FROM at_schedule_override WHERE override_id = ?", (override_id,),
            ).fetchone()[0], 0)

    def test_hr_sees_policy_and_employees_across_organization(self):
        response = self.client.get("/api/management/overview", headers=self._headers("DHR001"))
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertTrue(data["capabilities"]["policy_read"])
        codes = {employee["employee_code"] for employee in data["employees"]}
        self.assertTrue({"DMG001", "DSV001", "DUS001", "DWF001", "DNT001"} <= codes)
        self.assertIn("480167", codes)
        self.assertTrue(any(policy["policy_code"] == "DEMO-SELF-ATTENDANCE" for policy in data["policies"]))

    def test_manager_and_supervisor_cannot_read_policies(self):
        for code in ("DMG001", "DSV001"):
            with self.subTest(code=code):
                response = self.client.get("/api/management/overview", headers=self._headers(code))
                self.assertEqual(response.status_code, 200, response.text)
                self.assertFalse(response.json()["capabilities"]["policy_read"])
                self.assertEqual(response.json()["policies"], [])
                self.assertNotIn("DHR001", {item["employee_code"] for item in response.json()["employees"]})

    def test_employee_and_anonymous_cannot_read_management_overview(self):
        self.assertEqual(self.client.get("/api/management/overview").status_code, 401)
        self.assertEqual(
            self.client.get("/api/management/overview", headers=self._headers("DUS001")).status_code,
            403,
        )

    def test_readiness_list_uses_management_scope_and_current_responses(self):
        current = datetime.now(ZoneInfo("Asia/Bangkok")).replace(tzinfo=None)
        previous_date = (current.date() - timedelta(days=1)).isoformat()
        with sqlite3.connect(self.engine.url.database) as database:
            database.execute("DELETE FROM at_work_readiness WHERE employee_code IN ('DUS001', 'DWF001')")
            database.execute(
                "INSERT INTO at_work_readiness (employee_code, work_date, status, created_by, created_at) VALUES (?, ?, 'READY', ?, ?)",
                ("DUS001", current.date().isoformat(), "DUS001", current.isoformat()),
            )
            database.execute(
                "INSERT INTO at_work_readiness (employee_code, work_date, status, remark, created_by, created_at) VALUES (?, ?, 'NOT_READY', ?, ?, ?)",
                ("DWF001", previous_date, "Historical reason", "DWF001", current.isoformat()),
            )

        self.assertEqual(self.client.get("/api/management/readiness").status_code, 401)
        self.assertEqual(self.client.get(
            "/api/management/readiness", headers=self._headers("DUS001"),
        ).status_code, 403)
        def all_pages(path):
            rows = {}
            page = 1
            while True:
                url, _, query_string = path.partition("?")
                from urllib.parse import parse_qsl
                response = self.client.get(url, params={**dict(parse_qsl(query_string)), "page": page}, headers=self._headers("DHR001"))
                self.assertEqual(response.status_code, 200, response.text)
                report = response.json()
                self.assertLessEqual(len(report["employees"]), 20)
                rows.update({row["employee_code"]: row for row in report["employees"]})
                if page * report["page_size"] >= report["total"]:
                    return rows
                page += 1
        rows = all_pages("/api/management/readiness")
        self.assertTrue({"DMG001", "DSV001", "DUS001", "DWF001", "DNT001"} <= set(rows))
        self.assertIn("480167", rows)  # HR sees employees outside the demo manager's division
        self.assertTrue(rows["DUS001"]["ready"])
        self.assertFalse(rows["DWF001"]["ready"])
        self.assertIn("zone_name", rows["DUS001"])
        past_rows = all_pages(f"/api/management/readiness?work_date={previous_date}")
        self.assertEqual(past_rows["DWF001"]["status"], "NOT_READY")
        self.assertEqual(past_rows["DWF001"]["remark"], "Historical reason")
        self.assertEqual(past_rows["DUS001"]["status"], "NONE")

    def test_readiness_day_detail_shows_history_and_protects_attendance(self):
        work_date = "2026-11-03"
        with sqlite3.connect(self.engine.url.database) as database:
            database.execute(
                "DELETE FROM at_work_readiness WHERE employee_code=? AND work_date=?",
                ("DHR001", work_date),
            )
            database.executemany(
                "INSERT INTO at_work_readiness (employee_code, work_date, status, remark, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                [
                    ("DHR001", work_date, "NOT_READY", "ทดสอบเหตุผล", "DHR001", "2026-11-03 08:00:00"),
                    ("DHR001", work_date, "READY", None, "DHR001", "2026-11-03 08:05:00"),
                ],
            )
        headers = self._headers("DHR001")
        path = f"/api/attendance/readiness-list/DHR001/details?work_date={work_date}"
        response = self.client.get(path, headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        detail = response.json()
        self.assertEqual([event["status"] for event in detail["readiness_events"]], ["READY", "NOT_READY"])
        self.assertEqual(detail["readiness_events"][1]["remark"], "ทดสอบเหตุผล")
        self.assertTrue(detail["attendance_access"])
        self.assertIn(880025, {record["time_record_id"] for record in detail["attendance_records"]})

        with patch("app.api.endpoints.attendance_readiness._can_read_employee", return_value=False):
            protected = self.client.get(path, headers=headers)
        self.assertEqual(protected.status_code, 200, protected.text)
        self.assertFalse(protected.json()["attendance_access"])
        self.assertEqual(protected.json()["attendance_records"], [])

        forbidden = self.client.get(
            f"/api/attendance/readiness-list/NOT-A-PEER/details?work_date={work_date}",
            headers=headers,
        )
        self.assertEqual(forbidden.status_code, 403, forbidden.text)

    def test_management_attendance_route_requires_management_role(self):
        path = "/api/attendance/management/records"
        self.assertEqual(self.client.get(path).status_code, 401)
        self.assertEqual(self.client.get(path, headers=self._headers("DUS001")).status_code, 403)
        self.assertEqual(self.client.get(path, headers=self._headers("DHR001")).status_code, 200)
        admin_headers = {"Authorization": f"Bearer {create_access_token('ADM001')}"}
        self.assertEqual(self.client.get(path, headers=admin_headers).status_code, 200)

    def test_deactivating_position_management_removes_view(self):
        headers = self._headers("DMG001")
        with sqlite3.connect(self.engine.url.database) as database:
            database.execute("UPDATE positions SET is_management=0 WHERE position_id=2")
        self.assertEqual(self.client.get("/api/management/overview", headers=headers).status_code, 403)

    def test_narrow_policy_scope_does_not_expose_all_policies(self):
        headers = self._headers("DHR001")
        with sqlite3.connect(self.engine.url.database) as database:
            database.execute(
                "UPDATE at_authority SET auth_scope='DEPARTMENT', scope_json=? WHERE auth_id='DEMO-POLICY-SCOPE'",
                ('{"ids":[90]}',),
            )
        response = self.client.get("/api/management/overview", headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()["capabilities"]["policy_read"])
        self.assertEqual(response.json()["policies"], [])

    def test_other_field_employee_is_not_visible_to_manager_or_hr(self):
        with sqlite3.connect(self.engine.url.database) as database:
            database.execute(
                "INSERT INTO fields (field_id,field_name,created_by) VALUES (91,'DEMO Other Field','ADM001')"
            )
            database.execute(
                "INSERT INTO departments (department_id,department_name,field_id,created_by) VALUES (92,'DEMO Other Department',91,'ADM001')"
            )
            database.execute(
                "INSERT INTO divisions (division_id,division_name,field_id,department_id,created_by) VALUES (92,'DEMO Other Team',91,92,'ADM001')"
            )
            database.execute("""
                INSERT INTO employees (
                    employee_code,password,role_id,name_prefix_id,first_name,last_name,
                    birth_date,field_id,department_id,division_id,position_id,
                    is_active,created_by
                ) VALUES ('DXU001','Demo01',3,2,'DEMO Other','Scenario',
                          '1990-01-01',91,92,92,4,1,'ADM001')
            """)
            database.execute("""
                INSERT INTO at_time_record (employee_code,shift_id,work_date,checkin,checkout,created_by)
                VALUES ('DXU001',101,'2026-10-23','08:00','17:00','DXU001')
            """)
        for code in ("DMG001", "DSV001", "DHR001"):
            with self.subTest(actor=code):
                response = self.client.get("/api/management/overview", headers=self._headers(code))
                self.assertEqual(response.status_code, 200, response.text)
                self.assertNotIn("DXU001", {item["employee_code"] for item in response.json()["employees"]})
                report = self.client.get("/api/attendance/records", headers=self._headers(code))
                self.assertEqual(report.status_code, 200, report.text)
                self.assertNotIn("DXU001", {item["employee_code"] for item in report.json()["records"]})

    def test_demo_day_employee_uses_two_authorized_sites(self):
        headers = self._headers("DUS001")
        work_date = "2027-02-10"
        response = self.client.post("/api/time-records/", headers=headers, json={
            "employee_code": "DUS001", "created_by": "DUS001", "work_date": work_date,
            "checkin": "08:00", "current_latitude": 13.756331,
            "current_longitude": 100.501762,
        })
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["checkin_location_id"], 901)
        record_id = response.json()["time_record_id"]
        response = self.client.patch(f"/api/time-records/{record_id}", headers=headers, json={
            "updated_by": "DUS001", "checkout": "17:00",
            "current_latitude": 13.766331, "current_longitude": 100.511762,
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["checkout_location_id"], 902)

    def test_demo_employee_can_use_any_active_site(self):
        headers = self._headers("DWF001")
        work_date = "2026-10-30"
        response = self.client.post("/api/time-records/", headers=headers, json={
            "employee_code": "DWF001", "created_by": "DWF001", "work_date": work_date,
            "checkin": "08:00", "current_latitude": 13.756331,
            "current_longitude": 100.501762,
        })
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["checkin_location_id"], 901)

    def test_demo_employee_cannot_use_unassigned_site(self):
        headers = self._headers("DWF001")
        work_date = "2026-10-30"
        response = self.client.post("/api/time-records/", headers=headers, json={
            "employee_code": "DWF001", "created_by": "DWF001", "work_date": work_date,
            "checkin": "08:00", "current_latitude": 13.776331,
            "current_longitude": 100.521762,
        })
        self.assertEqual(response.status_code, 400, response.text)

    def test_inactive_shift_blocks_punch_even_with_policy_and_site(self):
        headers = self._headers("DUS001")
        with sqlite3.connect(self.engine.url.database) as database:
            database.execute("UPDATE at_shifts SET is_active=0 WHERE shift_id=101")
        response = self.client.post("/api/time-records/", headers=headers, json={
            "employee_code": "DUS001", "created_by": "DUS001",
            "work_date": datetime.now(ZoneInfo("Asia/Bangkok")).date().isoformat(),
            "checkin": "08:00", "current_latitude": 13.756331,
            "current_longitude": 100.501762,
        })
        self.assertEqual(response.status_code, 403, response.text)

    def test_attendance_uses_scheduled_half_day_shift(self):
        headers = self._headers("DUS001")
        response = self.client.post("/api/time-records/", headers=headers, json={
            "employee_code": "DUS001", "created_by": "DUS001", "work_date": "2026-10-31",
            "checkin": "08:00", "current_latitude": 13.756331,
            "current_longitude": 100.501762,
        })
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["shift_id"], 103)
        record_id = response.json()["time_record_id"]
        response = self.client.patch(f"/api/time-records/{record_id}", headers=headers, json={
            "updated_by": "DUS001", "checkout": "12:00",
            "current_latitude": 13.766331, "current_longitude": 100.511762,
        })
        self.assertEqual(response.status_code, 200, response.text)
        report = self.client.get("/api/attendance/records", headers=headers)
        self.assertEqual(report.status_code, 200, report.text)
        record = next(row for row in report.json()["records"] if row["time_record_id"] == record_id)
        self.assertEqual((record["scheduled_start"], record["scheduled_end"]), ("08:00", "12:00"))

    def test_attendance_rejects_weekly_day_off(self):
        headers = self._headers("DUS001")
        response = self.client.post("/api/time-records/", headers=headers, json={
            "employee_code": "DUS001", "created_by": "DUS001", "work_date": "2026-11-01",
            "checkin": "08:00", "current_latitude": 13.756331,
            "current_longitude": 100.501762,
        })
        self.assertEqual(response.status_code, 403, response.text)

    def test_attendance_uses_dated_shift_override(self):
        headers = self._headers("DHR001")
        response = self.client.post("/api/time-records/", headers=headers, json={
            "employee_code": "DHR001", "created_by": "DHR001", "work_date": "2026-10-31",
            "checkin": "08:00", "current_latitude": 13.756331,
            "current_longitude": 100.501762,
        })
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["shift_id"], 103)

    def test_admin_creates_personal_schedule_and_assignment(self):
        admin_headers = {"Authorization": f"Bearer {create_access_token('ADM001')}"}
        schedule = self.client.post("/api/attendance-schedules/", headers=admin_headers, json={
            "schedule_code": "TEST-PERSONAL-MON",
            "schedule_name": "Personal Monday half day",
            "items": [{"weekday": 1, "day_type": "WORK", "shift_id": 103, "work_mode": "ONSITE"}],
        })
        self.assertEqual(schedule.status_code, 201, schedule.text)
        schedule_id = schedule.json()["schedule_id"]
        assignment = self.client.post("/api/attendance-schedules/assignments", headers=admin_headers, json={
            "target_scope": "EMPLOYEE", "target_id": "DUS001", "schedule_id": schedule_id,
            "effective_from": "2026-11-02", "effective_to": "2026-11-02",
            "checkin_location_type": "REGISTERED", "checkin_location_id": 901,
            "checkout_location_type": "REGISTERED", "checkout_location_id": 902,
        })
        self.assertEqual(assignment.status_code, 201, assignment.text)
        with self.sessions() as database:
            from app.services.attendance_schedule import resolve_attendance_plan
            plan = resolve_attendance_plan(database, "DUS001", datetime(2026, 11, 2).date())
        self.assertEqual((plan.schedule_id, plan.shift_id), (schedule_id, 103))

    def test_one_department_assignment_covers_multiple_employees(self):
        admin_headers = {"Authorization": f"Bearer {create_access_token('ADM001')}"}
        response = self.client.post("/api/attendance-schedules/assignments", headers=admin_headers, json={
            "target_scope": "DEPARTMENT", "target_id": "90", "schedule_id": 2,
            "effective_from": "2027-01-04",
        })
        self.assertEqual(response.status_code, 201, response.text)
        with self.sessions() as database:
            from app.services.attendance_schedule import resolve_attendance_plan
            monday = datetime(2027, 1, 4).date()
            plans = [resolve_attendance_plan(database, code, monday) for code in ("DAD001", "DHR001")]
        self.assertEqual([plan.schedule_id for plan in plans], [2, 2])

    def test_employee_report_reads_recorded_punches_without_demo_tables(self):
        with sqlite3.connect(self.engine.url.database) as database:
            record_id = database.execute(
                "SELECT time_record_id FROM at_time_record WHERE employee_code='DUS001' ORDER BY time_record_id LIMIT 1"
            ).fetchone()[0]
            database.execute("UPDATE at_time_record SET checkin='08:20' WHERE time_record_id=?", (record_id,))
            database.execute("DROP TABLE IF EXISTS at_demo_attendance_scenarios")
            database.execute("DROP TABLE IF EXISTS at_demo_roster_days")
            database.execute("DROP TABLE IF EXISTS at_demo_roster_profiles")
        response = self.client.get("/api/attendance/records", headers=self._headers("DUS001"))
        self.assertEqual(response.status_code, 200, response.text)
        records = response.json()["records"]
        self.assertEqual({item["employee_code"] for item in records}, {"DUS001"})
        updated = next(item for item in records if item["time_record_id"] == record_id)
        self.assertEqual(updated["checkin"], "08:20")
        self.assertEqual(updated["status"], "RECORDED")
        self.assertEqual(updated["image_count"], 0)
        self.assertEqual(updated["scheduled_start"], "08:00")
        self.assertEqual(updated["scheduled_end"], "17:00")

    def test_attendance_report_does_not_count_late_checkout_as_overtime(self):
        with sqlite3.connect(self.engine.url.database) as database:
            database.execute("""
                INSERT INTO at_time_record (employee_code,shift_id,work_date,checkin,checkout,created_by)
                VALUES ('DUS001',101,'2026-10-27','08:00','19:00','DUS001')
            """)
        response = self.client.get("/api/attendance/records", headers=self._headers("DUS001"))
        self.assertEqual(response.status_code, 200, response.text)
        record = next(item for item in response.json()["records"] if item["work_date"] == "2026-10-27")
        self.assertEqual(record["overtime_mode"], "FIXED")
        self.assertIsNone(record["ot_schedule"])
        self.assertEqual(record["overtime_minutes"], 0)
        self.assertEqual(record["checkout"], "19:00")
        self.assertNotIn("EARLY", record["attendance_flags"])

        with sqlite3.connect(self.engine.url.database) as database:
            database.execute("UPDATE at_policies SET status='ACTIVE' WHERE policy_id=9103")
            database.execute("UPDATE at_authority SET active=1 WHERE auth_id='DEMO-OT-OPS-SCOPE'")
            database.execute("UPDATE at_policy_assignments SET status='ACTIVE' WHERE assignment_id='DEMO-OT-OPS-ASSIGN'")
        active_response = self.client.get("/api/attendance/records", headers=self._headers("DUS001"))
        self.assertEqual(active_response.status_code, 200, active_response.text)
        active_record = next(item for item in active_response.json()["records"] if item["work_date"] == "2026-10-27")
        self.assertEqual(active_record["ot_schedule"], "17:00–20:00")
        self.assertEqual(active_record["overtime_minutes"], 0)

    def test_emergency_checkout_examples_follow_personal_schedules(self):
        from app.services.attendance_schedule import resolve_attendance_plan

        with self.sessions() as database:
            registered = resolve_attendance_plan(database, "DHR001", datetime(2026, 10, 30).date())
            unregistered = resolve_attendance_plan(database, "DUS001", datetime(2026, 11, 4).date())
        self.assertEqual((registered.shift_id, registered.checkin_location_id, registered.checkout_location_id), (101, 901, 902))
        self.assertEqual((unregistered.shift_id, unregistered.checkin_location_id, unregistered.checkout_location_type), (101, 901, "UNREGISTERED"))

        hr_report = self.client.get("/api/attendance/records", headers=self._headers("DHR001"))
        self.assertEqual(hr_report.status_code, 200, hr_report.text)
        rows = hr_report.json()["records"]
        registered_record = next(row for row in rows if row["employee_code"] == "DHR001" and row["work_date"] == "2026-10-30")
        unregistered_record = next(row for row in rows if row["employee_code"] == "DUS001" and row["work_date"] == "2026-11-04")
        self.assertEqual((registered_record["checkin_location_name"], registered_record["checkout_location_name"]), ("DEMO Office A (fictional)", "DEMO Site B (fictional)"))
        self.assertEqual(unregistered_record["checkout_location_name"], "สถานที่นอกระบบ")
        self.assertGreaterEqual(unregistered_record["image_count"], 1)

    def test_partial_day_wfh_and_location_combination_examples(self):
        response = self.client.get("/api/attendance/records", headers=self._headers("DHR001"))
        self.assertEqual(response.status_code, 200, response.text)
        records = {(row["employee_code"], row["work_date"]): row for row in response.json()["records"]}

        afternoon_ill = records[("DHR001", "2026-11-02")]
        self.assertEqual((afternoon_ill["checkin"], afternoon_ill["checkout"], afternoon_ill["scheduled_end"]), ("08:00", "12:00", "12:00"))
        morning_ill = records[("DUS001", "2026-11-09")]
        self.assertEqual((morning_ill["checkin"], morning_ill["checkout"], morning_ill["scheduled_start"]), ("13:00", "17:00", "13:00"))

        registered_wfh = records[("DWF001", "2026-11-02")]
        self.assertEqual((registered_wfh["checkin_location_name"], registered_wfh["checkout_location_name"]), ("DEMO WFH site (fictional)", "DEMO WFH site (fictional)"))
        unregistered_wfh = records[("DWF001", "2026-10-28")]
        self.assertEqual((unregistered_wfh["checkin_location_name"], unregistered_wfh["checkout_location_name"]), ("สถานที่นอกระบบ", "สถานที่นอกระบบ"))
        self.assertGreaterEqual(unregistered_wfh["image_count"], 2)

        unregistered_in = records[("DUS001", "2026-11-05")]
        self.assertEqual((unregistered_in["checkin_location_name"], unregistered_in["checkout_location_name"]), ("สถานที่นอกระบบ", "DEMO Site B (fictional)"))
        self.assertGreaterEqual(unregistered_in["image_count"], 1)
        both_unregistered = records[("DUS001", "2026-11-06")]
        self.assertEqual((both_unregistered["checkin_location_name"], both_unregistered["checkout_location_name"]), ("สถานที่นอกระบบ", "สถานที่นอกระบบ"))
        self.assertGreaterEqual(both_unregistered["image_count"], 2)

    def test_approval_simulation_shows_routes_without_changing_punches(self):
        admin_headers = {"Authorization": f"Bearer {create_access_token('ADM001')}"}
        response = self.client.get("/api/attendance-approval-simulation/", headers=admin_headers)
        self.assertEqual(response.status_code, 200, response.text)
        requests = {row["request_id"]: row for row in response.json()}
        self.assertGreaterEqual(len(requests), 8)
        self.assertEqual(requests["SIM-WFH-REGISTERED"]["status"], "APPROVED")
        self.assertEqual(requests["SIM-WFH-UNREGISTERED"]["status"], "PENDING")
        self.assertEqual(requests["SIM-LOCATION-UU"]["status"], "REJECTED")
        self.assertEqual(requests["SIM-LOCATION-UR"]["required_approvers"], ["DEPARTMENT", "HR"])
        self.assertTrue(all(row["simulation_only"] for row in requests.values()))

        what_if = self.client.post("/api/attendance-approval-simulation/evaluate", headers=admin_headers, json={
            "approval_route": "SUPERVISOR_HR",
            "decisions": {"SUPERVISOR": "APPROVED", "HR": "APPROVED"},
        })
        self.assertEqual(what_if.status_code, 200, what_if.text)
        self.assertEqual((what_if.json()["status"], what_if.json()["simulated_verified"]), ("APPROVED", True))
        self.assertEqual(self.client.get("/api/attendance-approval-simulation/").status_code, 401)

        with sqlite3.connect(self.engine.url.database) as database:
            self.assertGreaterEqual(database.execute("SELECT COUNT(*) FROM at_action_logs WHERE event_type='SIMULATED_APPROVAL_STEP'").fetchone()[0], 12)
            self.assertEqual(database.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name LIKE 'at_simulated_%'").fetchone()[0], 0)
            detail = json.loads(database.execute(
                "SELECT details_json FROM at_action_logs WHERE event_id='SIM:STEP:SIM-LOCATION-UR:HR'"
            ).fetchone()[0])
            self.assertEqual(detail["approver_name_at_event"], "DEMO HR Scenario")

    def test_night_shift_sick_leave_route_examples_cross_midnight(self):
        headers = {"Authorization": f"Bearer {create_access_token('ADM001')}"}
        response = self.client.get("/api/attendance-approval-simulation/", headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        rows = {row["request_id"]: row for row in response.json()}
        expected = {
            "SIM-NIGHT-SICK-SUPERVISOR": (["SUPERVISOR"], "APPROVED"),
            "SIM-NIGHT-SICK-DEPARTMENT": (["DEPARTMENT"], "APPROVED"),
            "SIM-NIGHT-SICK-SUPERVISOR-HR": (["SUPERVISOR", "HR"], "APPROVED"),
            "SIM-NIGHT-SICK-DEPARTMENT-HR": (["DEPARTMENT", "HR"], "PENDING"),
            "SIM-NIGHT-SICK-HR": (["HR"], "REJECTED"),
        }
        for request_id, (roles, status) in expected.items():
            with self.subTest(request_id=request_id):
                row = rows[request_id]
                self.assertEqual((row["required_approvers"], row["status"]), (roles, status))
                self.assertEqual((row["work_date"], row["leave_start_at"], row["leave_end_at"]),
                                 ("2026-11-05", "2026-11-06 02:00", "2026-11-06 05:00"))
                self.assertEqual(row["request_kind"], "PARTIAL_SICK")
        with sqlite3.connect(self.engine.url.database) as database:
            punch = database.execute("""SELECT shift_id,checkin,checkout FROM at_time_record
                WHERE employee_code='DNT001' AND work_date='2026-11-05'""").fetchone()
        self.assertEqual(punch, (102, "2026-11-05 20:00", "2026-11-06 02:00"))

    def test_time_rule_simulation_covers_person_group_week_and_month(self):
        admin_headers = {"Authorization": f"Bearer {create_access_token('ADM001')}"}
        response = self.client.get("/api/attendance-time-simulation/rules", headers=admin_headers)
        self.assertEqual(response.status_code, 200, response.text)
        rules = {row["rule_id"]: row for row in response.json()}
        self.assertGreaterEqual(len(rules), 7)
        department_late = rules["SIM-RAIN-LATE-DEPT-3D"]["sample_result"]
        self.assertEqual((department_late["normal_threshold"], department_late["simulated_threshold"]), ("08:00", "10:00"))
        self.assertEqual((department_late["normal_on_time"], department_late["simulated_on_time"]), (False, True))
        department_early = rules["SIM-RAIN-EARLY-DEPT-WEEK"]["sample_result"]
        self.assertEqual((department_early["normal_threshold"], department_early["simulated_threshold"]), ("17:00", "15:00"))
        self.assertEqual((department_early["normal_on_time"], department_early["simulated_on_time"]), (False, True))
        self.assertEqual(rules["SIM-LATE-PERSON-DAY"]["sample_result"]["applied_rule_id"], "SIM-LATE-PERSON-DAY")
        self.assertEqual(rules["SIM-RAIN-EARLY-ALL-WEEK"]["sample_result"]["applied_rule_id"], "SIM-RAIN-EARLY-ALL-WEEK")
        self.assertEqual(rules["SIM-LATE-ALL-MONTH-APPROVED"]["sample_result"]["applied_rule_id"], "SIM-LATE-ALL-MONTH-APPROVED")
        self.assertNotEqual(rules["SIM-RAIN-LATE-ALL-MONTH"]["sample_result"]["applied_rule_id"], "SIM-RAIN-LATE-ALL-MONTH")
        self.assertNotEqual(rules["SIM-RAIN-LATE-FIELD-WEEK"]["sample_result"]["applied_rule_id"], "SIM-RAIN-LATE-FIELD-WEEK")

        what_if = self.client.post("/api/attendance-time-simulation/evaluate", headers=admin_headers, json={
            "employee_code": "DUS001", "work_date": "2026-11-11",
            "punch_kind": "CHECKIN", "punch_time": "09:30",
        })
        self.assertEqual(what_if.status_code, 200, what_if.text)
        self.assertTrue(what_if.json()["within_capture_window"])
        self.assertTrue(what_if.json()["simulated_on_time"])
        self.assertEqual(self.client.get("/api/attendance-time-simulation/rules").status_code, 401)

    def test_simulated_request_and_approval_append_action_events(self):
        admin_headers = {"Authorization": f"Bearer {create_access_token('ADM001')}"}
        with sqlite3.connect(self.engine.url.database) as database:
            before = database.execute("SELECT COUNT(*) FROM at_action_logs").fetchone()[0]
            record_id = database.execute("SELECT time_record_id FROM at_time_record WHERE employee_code='DUS001' AND work_date='2026-11-04'").fetchone()[0]

        created = self.client.post("/api/attendance-approval-simulation/requests", headers=admin_headers, json={
            "employee_code": "DUS001", "time_record_id": record_id,
            "request_kind": "LOCATION_CHANGE", "approval_route": "SUPERVISOR_HR",
            "reason": "Emergency client visit",
        })
        self.assertEqual(created.status_code, 201, created.text)
        request_id = created.json()["request_id"]
        supervisor = self.client.post(f"/api/attendance-approval-simulation/requests/{request_id}/decisions", headers=admin_headers, json={
            "approver_role": "SUPERVISOR", "decision": "APPROVED",
        })
        self.assertEqual((supervisor.status_code, supervisor.json()["status"]), (201, "PENDING"))
        hr = self.client.post(f"/api/attendance-approval-simulation/requests/{request_id}/decisions", headers=admin_headers, json={
            "approver_role": "HR", "decision": "APPROVED",
            "remark": "Evidence reviewed",
        })
        self.assertEqual((hr.status_code, hr.json()["status"]), (201, "APPROVED"))
        listing = self.client.get("/api/attendance-approval-simulation/", headers=admin_headers)
        new_row = next(row for row in listing.json() if row["request_id"] == request_id)
        self.assertEqual(new_row["status"], "APPROVED")
        self.assertEqual(len(new_row["approval_steps"]), 2)
        with sqlite3.connect(self.engine.url.database) as database:
            self.assertEqual(database.execute("SELECT COUNT(*) FROM at_action_logs").fetchone()[0], before + 3)
            self.assertEqual(database.execute("SELECT COUNT(*) FROM at_action_logs WHERE resource_id=?", (request_id,)).fetchone()[0], 3)
            request_detail = json.loads(database.execute(
                "SELECT details_json FROM at_action_logs WHERE event_id=?", (created.json()["event_id"],)
            ).fetchone()[0])
            approval_detail = json.loads(database.execute(
                "SELECT details_json FROM at_action_logs WHERE event_id=?", (hr.json()["event_id"],)
            ).fetchone()[0])
        self.assertEqual(request_detail["actor_name_at_event"], "DEMO Employee Scenario")
        self.assertEqual(request_detail["reason"], "Emergency client visit")
        self.assertEqual(approval_detail["approver_name_at_event"], "System Admin")
        self.assertEqual(approval_detail["remark"], "Evidence reviewed")

    def test_hr_report_is_scoped_and_own_records_remain_visible_without_grant(self):
        headers = self._headers("DHR001")
        response = self.client.get("/api/attendance/records", headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertGreaterEqual(len(response.json()["records"]), 12)
        self.assertEqual(self.client.get("/api/attendance/records").status_code, 401)
        with sqlite3.connect(self.engine.url.database) as database:
            database.execute(
                "UPDATE at_policy_assignments SET status='SUSPENDED' WHERE assignment_id='DEMO-HR-STAFF'"
            )
        response = self.client.get("/api/attendance/records", headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual({item["employee_code"] for item in response.json()["records"]}, {"DHR001"})

    def test_personal_report_includes_schedule_days_without_changing_punches(self):
        response = self.client.get(
            "/api/attendance/records?scope=self&include_schedule=true&from_date=2026-11-01&to_date=2026-11-10",
            headers={"Authorization": f"Bearer {create_access_token('680708')}"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        records = {row["work_date"]: row for row in response.json()["records"]}
        self.assertEqual(len(records), 10)
        self.assertEqual(records["2026-11-01"]["status"], "OFF")
        self.assertEqual(records["2026-11-02"]["status"], "MISSING_PUNCH")
        self.assertIsNone(records["2026-11-02"]["time_record_id"])
        self.assertIsNone(records["2026-11-02"]["schedule_note"])
        self.assertIsNone(records["2026-11-01"]["schedule_note"])
        recorded = records["2026-11-10"]
        self.assertIsNone(recorded["schedule_note"])
        self.assertEqual((recorded["checkin"], recorded["checkout"]), ("2026-11-10 16:21:58", "2026-11-10 16:22:24"))
        self.assertEqual(recorded["attendance_flags"], ["LATE", "EARLY"])
        self.assertEqual((recorded["late_minutes"], recorded["early_minutes"]), (502, 38))

    def test_personal_report_preserves_pre_schedule_punches_and_excludes_empty_days(self):
        headers = {"Authorization": f"Bearer {create_access_token('680708')}"}
        response = self.client.get(
            "/api/attendance/personal/records?from_date=2026-10-29&to_date=2026-11-03",
            headers=headers,
        )
        self.assertEqual(response.status_code, 200, response.text)
        records = response.json()["records"]
        by_date = {row["work_date"]: row for row in records}
        self.assertEqual(set(by_date), {"2026-10-29", "2026-10-30", "2026-11-01", "2026-11-02", "2026-11-03"})
        self.assertTrue(all(by_date[day]["source"] == "ATTENDANCE" for day in ("2026-10-29", "2026-10-30")))
        self.assertTrue(all(by_date[day]["schedule_assign_id"] is None for day in ("2026-10-29", "2026-10-30")))
        for day in ("2026-11-01", "2026-11-02", "2026-11-03"):
            self.assertEqual(by_date[day]["source"], "SCHEDULE")
            self.assertEqual(by_date[day]["schedule_name"], "65655-half")
            self.assertEqual(by_date[day]["schedule_effective_from"], "2026-11-01")

        recorded_day = self.client.get(
            "/api/attendance/personal/records?from_date=2026-11-10&to_date=2026-11-10",
            headers=headers,
        ).json()["records"][0]
        self.assertEqual(recorded_day["source"], "ATTENDANCE")
        self.assertEqual(recorded_day["schedule_effective_from"], "2026-11-01")
        self.assertEqual(recorded_day["schedule_name"], "65655-half")

    def test_demo_admin_can_open_admin_workspace_and_own_records(self):
        headers = self._headers("DAD001")
        workspace = self.client.get("/api/admin/workspace", headers=headers)
        self.assertEqual(workspace.status_code, 200, workspace.text)
        self.assertEqual(workspace.json()["actor"], "DAD001")
        for section in ("employees", "policies", "assignments", "authorities", "action-registry", "action-logs"):
            response = self.client.get(f"/api/admin/catalog/{section}", headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIsInstance(response.json(), list)
        self.assertEqual(self.client.get("/api/admin/catalog/policies").status_code, 401)
        self.assertEqual(
            self.client.get("/api/admin/catalog/policies", headers=self._headers("DHR001")).status_code,
            403,
        )
        records = self.client.get("/api/attendance/records", headers=headers)
        self.assertEqual(records.status_code, 200, records.text)
        self.assertEqual(
            {item["employee_code"] for item in records.json()["records"]},
            {"DAD001"},
        )

    def test_admin_catalog_shows_recorded_action_events(self):
        with sqlite3.connect(self.engine.url.database) as database:
            database.execute("""
                INSERT INTO at_action_logs (
                    event_id, action_instance_id, action_code, event_type,
                    actor_employee_code, resource_type, resource_id,
                    decision, details_json, idempotency_key
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                "catalog-event-test", "attendance:DUS001:2026-10-23",
                "attendance.checkin", "DECISION", "DUS001", "ATTENDANCE",
                "2026-10-23", "DENY", '{}', "catalog-event-test",
            ))
        response = self.client.get("/api/admin/catalog/action-logs", headers=self._headers("DAD001"))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()[0]["event_id"], "catalog-event-test")
        self.assertEqual(response.json()[0]["decision"], "DENY")

    def test_removed_demo_routes_are_not_available(self):
        headers = self._headers("DAD001")
        self.assertEqual(self.client.get("/api/demo/roster-drafts", headers=headers).status_code, 404)
        self.assertEqual(self.client.get("/api/demo/attendance-scenarios", headers=headers).status_code, 404)

    def test_demo_night_shift_accepts_next_day_checkout(self):
        headers = self._headers("DNT001")
        work_date = "2027-02-10"
        response = self.client.post("/api/time-records/", headers=headers, json={
            "employee_code": "DNT001", "created_by": "DNT001", "work_date": work_date,
            "checkin": "20:00", "current_latitude": 13.766331,
            "current_longitude": 100.511762,
        })
        self.assertEqual(response.status_code, 201, response.text)
        record_id = response.json()["time_record_id"]
        checkout_date = (datetime.fromisoformat(work_date) + timedelta(days=1)).date().isoformat()
        response = self.client.patch(f"/api/time-records/{record_id}", headers=headers, json={
            "updated_by": "DNT001", "checkout": f"{checkout_date}T05:00:00",
            "current_latitude": 13.766331, "current_longitude": 100.511762,
        })
        self.assertEqual(response.status_code, 200, response.text)

    def _evaluate_leave_policy(self, **changes):
        payload = {
            'employee_code': 'DNT001', 'request_assignment_id': 'SIM-LV-REQ-SUPERVISOR_HR',
            'evaluation_date': '2026-11-06',
            'decisions': {'DSV001': 'APPROVED', 'DHR001': 'APPROVED'},
            **changes,
        }
        return self.client.post('/api/attendance-approval-simulation/policy-evaluate', json=payload,
                               headers={'Authorization': f"Bearer {create_access_token('ADM001')}"})

    def test_leave_policy_derives_route_and_scoped_approvers(self):
        response = self._evaluate_leave_policy()
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result['status'], 'APPROVED')
        self.assertEqual(result['approval_route'], 'SUPERVISOR_HR')
        self.assertEqual(result['request_authorization']['assignment_subject_type'], 'DEPARTMENT')
        self.assertEqual([s['actor_employee_code'] for s in result['steps']], ['DSV001', 'DHR001'])
        self.assertTrue(all(s['policy_assignment_id'] and s['authority_id'] for s in result['steps']))
        self.assertEqual(self._evaluate_leave_policy(employee_code='DHR001').json()['status'], 'DENIED')
        self.assertEqual(self._evaluate_leave_policy(evaluation_date='2026-12-01').json()['status'], 'DENIED')

    def test_leave_policy_rejects_unassigned_reviewer_and_out_of_order_hr(self):
        self.assertEqual(self._evaluate_leave_policy(decisions={'DUS001': 'APPROVED'}).status_code, 400)
        result = self._evaluate_leave_policy(decisions={'DHR001': 'APPROVED'}).json()
        self.assertEqual(result['status'], 'DENIED')
        self.assertEqual(result['steps'][1]['decision'], 'BLOCKED')

    def test_leave_policy_checks_review_grant_and_prevents_self_approval(self):
        with sqlite3.connect(self.engine.url.database) as db:
            db.execute("UPDATE at_policy_assignments SET status='SUSPENDED' WHERE assignment_id='SIM-LV-REVIEW-HR'")
        result = self._evaluate_leave_policy().json()
        self.assertEqual(result['status'], 'DENIED')
        self.assertEqual(result['steps'][1]['decision'], 'UNAUTHORIZED')
        with sqlite3.connect(self.engine.url.database) as db:
            db.execute("UPDATE at_policy_assignments SET subject_id='DNT001' WHERE assignment_id='SIM-LV-REVIEW-SUPERVISOR'")
        result = self._evaluate_leave_policy(decisions={'DNT001': 'APPROVED'}).json()
        self.assertEqual(result['steps'][0]['authorization_result'], 'DENY')
        self.assertIn('Self approval', result['steps'][0]['reason'])

    def test_leave_policy_requires_active_authority_and_action(self):
        with sqlite3.connect(self.engine.url.database) as db:
            db.execute("UPDATE at_authority SET active=0 WHERE auth_id='SIM-LEAVE-DEPT91'")
        self.assertEqual(self._evaluate_leave_policy().json()['status'], 'DENIED')
        with sqlite3.connect(self.engine.url.database) as db:
            db.execute("UPDATE at_authority SET active=1 WHERE auth_id='SIM-LEAVE-DEPT91'")
            db.execute("UPDATE at_action_registry SET is_active=0 WHERE action_code='leave.simulate_review'")
        self.assertEqual(self._evaluate_leave_policy().json()['status'], 'DENIED')

    def test_leave_policy_reviewer_policy_role_must_match_route(self):
        with sqlite3.connect(self.engine.url.database) as db:
            db.execute("UPDATE at_policies SET rules_json=json_set(rules_json,'$.approval_role','SUPERVISOR') WHERE policy_code='SIM-LEAVE-REVIEW-HR'")
        result = self._evaluate_leave_policy().json()
        self.assertEqual(result['status'], 'DENIED')
        self.assertEqual(result['steps'][1]['decision'], 'UNAUTHORIZED')

    def test_other_attendance_policy_simulations_use_matching_grants(self):
        headers = {"Authorization": f"Bearer {create_access_token('ADM001')}"}
        scenarios = (
            ("WFH", "WFH-HOME", "DWF001", "2026-11-02", {"DSV001": "APPROVED"}, "APPROVED"),
            ("WFH", "WFH-UNREGISTERED", "DWF001", "2026-10-28", {"DSV001": "APPROVED"}, "PENDING"),
            ("ATTENDANCE_EXCEPTION", "UNUSUAL-BOTH", "DUS001", "2026-11-06", {"DHR001": "REJECTED"}, "REJECTED"),
            ("OVERTIME", "OVERTIME-DAY", "DUS001", "2026-11-10", {"DMG001": "APPROVED", "DHR001": "APPROVED"}, "APPROVED"),
            ("OVERSEAS", "OVERSEAS-REGISTERED", "DUS001", "2026-11-12", {"DMG001": "APPROVED", "DHR001": "APPROVED"}, "APPROVED"),
        )
        for kind, code, employee, day, decisions, expected in scenarios:
            with self.subTest(code=code):
                response = self.client.post('/api/attendance-approval-simulation/policy-evaluate', headers=headers,
                    json={'scenario_kind': kind, 'employee_code': employee,
                          'request_assignment_id': 'SIM-ATT-Q-' + code,
                          'evaluation_date': day, 'decisions': decisions})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()['status'], expected)
                self.assertEqual(response.json()['scenario_kind'], kind)
        mismatch = self.client.post('/api/attendance-approval-simulation/policy-evaluate', headers=headers,
            json={'scenario_kind': 'OVERTIME', 'employee_code': 'DWF001',
                  'request_assignment_id': 'SIM-ATT-Q-WFH-HOME', 'evaluation_date': '2026-11-02'})
        self.assertEqual(mismatch.json()['status'], 'DENIED')
        with sqlite3.connect(self.engine.url.database) as db:
            rows = db.execute("SELECT policy_id,policy_assignment_id,authority_id,details_json FROM at_action_logs WHERE resource_id LIKE 'SIM-POLICY-WFH-%' OR resource_id LIKE 'SIM-POLICY-OVERTIME-%' OR resource_id LIKE 'SIM-POLICY-OVERSEAS-%' OR resource_id LIKE 'SIM-POLICY-UNUSUAL-%'").fetchall()
        self.assertEqual(len(rows), 24)
        self.assertTrue(all(all(v is not None for v in row[:3]) and
                            json.loads(row[3]).get('schedule_assignment_id') is not None for row in rows))

    def test_real_employee_senior_scope_simulation_uses_branch_levels(self):
        headers = {"Authorization": f"Bearer {create_access_token('ADM001')}"}
        checks = (
            ('570307', 'SIM-DIV10-570307', '480317', '570156'),
            ('600424', 'SIM-DIV10-600424', '480317', '570156'),
            ('610457', 'SIM-DIV10-610457', '480317', '570156'),
            ('470334', 'SIM-DEPT6-470334', '480317', '600421'),
            ('ADM001', 'SIM-FIELD4-ADM001', '480317', '680708'),
        )
        for reviewer, assignment, inside, outside in checks:
            for target, expected in ((inside, 'ALLOW'), (outside, 'DENY')):
                with self.subTest(reviewer=reviewer, target=target):
                    response = self.client.post('/api/attendance-approval-simulation/scope-evaluate',
                        headers=headers, json={'scenario_kind': 'ATTENDANCE_EXCEPTION',
                            'reviewer_code': reviewer, 'target_employee_code': target,
                            'assignment_id': assignment, 'evaluation_date': '2026-10-29'})
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.json()['authorization_result'], expected)
        with sqlite3.connect(self.engine.url.database) as db:
            db.execute("UPDATE employees SET division_id=9 WHERE employee_code='600424'")
        changed = self.client.post('/api/attendance-approval-simulation/scope-evaluate',
            headers=headers, json={'scenario_kind': 'ATTENDANCE_EXCEPTION',
                'reviewer_code': '600424', 'target_employee_code': '480317',
                'assignment_id': 'SIM-DIV10-600424', 'evaluation_date': '2026-10-29'})
        self.assertEqual(changed.json()['authorization_result'], 'DENY')
        with sqlite3.connect(self.engine.url.database) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM at_action_logs WHERE event_type='SIMULATED_ORG_SCOPE_CHECK'").fetchone()[0], 10)

    def test_hierarchy_escalation_routes_use_each_senior_level(self):
        headers = {"Authorization": f"Bearer {create_access_token('ADM001')}"}
        def evaluate(route, decisions):
            response = self.client.post('/api/attendance-approval-simulation/policy-evaluate',
                headers=headers, json={'scenario_kind': 'HIERARCHY',
                    'employee_code': '480317', 'request_assignment_id': 'SIM-HIER-Q-' + route,
                    'evaluation_date': '2026-10-29', 'decisions': decisions})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()
        expected = {
            'DIVISION_ONLY': (['DIVISION'], {'570307': 'APPROVED'}),
            'DIVISION_DEPARTMENT': (['DIVISION', 'DEPARTMENT'],
                                    {'570307': 'APPROVED', '470334': 'APPROVED'}),
            'DIVISION_FIELD': (['DIVISION', 'FIELD'],
                               {'570307': 'APPROVED', 'ADM001': 'APPROVED'}),
            'DEPARTMENT_FIELD': (['DEPARTMENT', 'FIELD'],
                                 {'470334': 'APPROVED', 'ADM001': 'APPROVED'}),
            'DIVISION_DEPARTMENT_FIELD': (['DIVISION', 'DEPARTMENT', 'FIELD'],
                                          {'570307': 'APPROVED', '470334': 'APPROVED', 'ADM001': 'APPROVED'}),
        }
        for route, (roles, decisions) in expected.items():
            with self.subTest(route=route):
                result = evaluate(route, decisions)
                self.assertEqual(result['status'], 'APPROVED')
                self.assertEqual([step['approver_role'] for step in result['steps']], roles)
                self.assertEqual([step['authority_type_at_event'] for step in result['steps']], roles)
        blocked = evaluate('DIVISION_DEPARTMENT_FIELD', {'470334': 'APPROVED'})
        self.assertEqual(blocked['status'], 'DENIED')
        self.assertEqual(blocked['steps'][1]['decision'], 'BLOCKED')
        with sqlite3.connect(self.engine.url.database) as db:
            db.execute("UPDATE at_policy_assignments SET auth_id='SIM-DIV10-REVIEW' WHERE assignment_id='SIM-HIER-R-FIELD'")
        wrong_scope = evaluate('DIVISION_FIELD', {'570307': 'APPROVED', 'ADM001': 'APPROVED'})
        self.assertEqual(wrong_scope['status'], 'DENIED')
        self.assertEqual(wrong_scope['steps'][1]['decision'], 'UNAUTHORIZED')
        with sqlite3.connect(self.engine.url.database) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM at_action_logs WHERE event_type IN ('SIMULATED_HIERARCHY_REQUEST','SIMULATED_HIERARCHY_REVIEW')").fetchone()[0], 15)
