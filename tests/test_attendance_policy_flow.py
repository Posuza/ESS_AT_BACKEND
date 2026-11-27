import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.api.endpoints.user import user_auth as auth_endpoint
from app.core import get_db as core_get_db
from app.core.db.engine import get_db as wrapped_get_db
from app.main import app


class TestAttendancePolicyFlow(TestCase):
    def setUp(self):
        self.temporary_directory = TemporaryDirectory()
        database_path = Path(self.temporary_directory.name) / "attendance.db"
        source_path = Path(__file__).resolve().parents[2] / "database" / "guts_ess_dev.db"
        with sqlite3.connect(source_path) as source, sqlite3.connect(database_path) as target:
            source.backup(target)

        self.engine = create_engine(f"sqlite:///{database_path}")
        self.session_factory = sessionmaker(bind=self.engine)
        self.today = datetime.now(ZoneInfo("Asia/Bangkok")).date()
        with sqlite3.connect(database_path) as database:
            # Exercise only this suite's TEST-PA grant. The development fixture
            # also has a valid department 9 grant for employee 036259.
            database.execute(
                "UPDATE at_policy_assignments SET status='SUSPENDED' WHERE assignment_id='ATT-DEPT-9'"
            )
            database.execute(
                """UPDATE at_shifts SET start_time='08:00:00',end_time='17:00:00',
                    crosses_midnight=0,checkin_open_before_minutes=180,
                    checkin_open_after_minutes=240,checkout_open_before_minutes=480,
                    checkout_open_after_minutes=419 WHERE shift_id=1"""
            )
            database.execute(
                "INSERT INTO at_schedule (schedule_id,schedule_code,schedule_name,created_by) VALUES (900,'TEST-BASE','Test daily schedule','ADM001')"
            )
            database.execute(
                "INSERT INTO at_attendance_schedule_item (schedule_id,sequence_no,match_type,shift_id,weekday,day_type,work_mode) VALUES (900,?,'WEEKDAY',1,?,'WORK','ONSITE')",
                (self.today.isoweekday(), self.today.isoweekday()),
            )
            database.execute(
                "INSERT INTO at_schedule_assignment (target_scope,target_id,schedule_id,effective_from,checkin_location_type,checkout_location_type,created_by) VALUES ('EMPLOYEE','036259',900,?,'REGISTERED','REGISTERED','ADM001')",
                ((self.today - timedelta(days=1)).isoformat(),),
            )
            database.execute("UPDATE at_action_registry SET is_active=1 WHERE action_code IN ('attendance.checkin','attendance.checkout')")
            database.execute(
                "INSERT INTO at_authority (auth_id,auth_name,auth_scope,scope_json,active) VALUES (?,?,?,?,1)",
                ("TEST-SCOPE", "Test employee scope", "EMPLOYEE", '{"ids":["036259"]}'),
            )
            database.execute(
                "INSERT INTO at_policies (policy_id,policy_code,policy_name,policy_category,rules_json,protected_rules_json,status,created_by) VALUES (999,?,?,?,?,?,'ACTIVE','ADM001')",
                ("TEST-ATTENDANCE", "Test attendance", "ATTENDANCE", '{"grants":[{"resource":"attendance","actions":["checkin","checkout"]}]}', "{}"),
            )
            database.execute(
                "INSERT INTO at_policy_assignments (assignment_id,auth_id,policy_id,subject_type,subject_id,overrides_json,effective_from,status,assigned_by,approved_by) VALUES ('TEST-PA','TEST-SCOPE',999,'EMPLOYEE','036259','{}',?,'ACTIVE','ADM001','ADM001')",
                ((self.today - timedelta(days=1)).isoformat(),),
            )
            database.executemany(
                "INSERT INTO at_site_location (location_id,location_name,latitude,longitude,radius_meter,created_by) VALUES (?,?,?,?,100,'ADM001')",
                [
                    (1, "Office A", 13.756331, 100.501762),
                    (2, "Office B", 13.766331, 100.511762),
                ],
            )
            self.password = database.execute(
                "SELECT password FROM employees WHERE employee_code='036259'"
            ).fetchone()[0]

        def override_database():
            with self.session_factory() as session:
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

    def _login(self):
        response = self.client.post(
            "/api/auth/login",
            json={"employee_code": "036259", "password": self.password},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    def _checkin(self, headers, latitude=13.756331, longitude=100.501762):
        return self.client.post(
            "/api/time-records/", headers=headers,
            json={
                "employee_code": "036259", "created_by": "036259",
                "work_date": self.today.isoformat(), "checkin": "08:00",
                "current_latitude": latitude, "current_longitude": longitude,
            },
        )

    def _event_rows(self):
        with self.session_factory() as session:
            return session.connection().exec_driver_sql(
                "SELECT action_code,decision,policy_id,policy_assignment_id,authority_id FROM at_action_logs WHERE actor_employee_code='036259' ORDER BY occurred_at,event_id"
            ).all()

    def test_checkin_image_path_is_stored_on_time_record(self):
        headers = self._login()

        with patch(
            "app.services.time_record.ImageStorageService.save_time_record_image",
            return_value="/uploads/time_record/test/checkin/001.jpg",
        ):
            response = self.client.post(
                "/api/time-records/",
                headers=headers,
                json={
                    "employee_code": "036259",
                    "created_by": "036259",
                    "work_date": self.today.isoformat(),
                    "checkin": "08:00",
                    "current_latitude": 13.756331,
                    "current_longitude": 100.501762,
                    "images_checkin_1": "data:image/jpeg;base64,test",
                },
            )

        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(
            response.json()["images_checkin_1"],
            "/uploads/time_record/test/checkin/001.jpg",
        )
        detail = self.client.get(
            f"/api/attendance/records/{response.json()['time_record_id']}",
            headers=headers,
        )
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["employee_code"], "036259")
        self.assertEqual(
            detail.json()["images_checkin"],
            ["/uploads/time_record/test/checkin/001.jpg"],
        )

    def test_employee_attendance_context_uses_effective_schedule(self):
        response = self.client.get("/api/attendance/context", headers=self._login())

        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["employee_code"], "036259")
        self.assertEqual(payload["work_date"], self.today.isoformat())
        self.assertEqual(payload["status"], "WORK")
        self.assertEqual(payload["schedule_code"], "TEST-BASE")
        self.assertEqual(payload["shift_id"], 1)
        self.assertEqual(
            payload["allowed_locations"][0]["allowed_actions"],
            ["CHECKIN", "CHECKOUT"],
        )

    def test_login_checkin_checkout_different_sites_and_linked_events(self):
        headers = self._login()
        checkin = self._checkin(headers)
        self.assertEqual(checkin.status_code, 201, checkin.text)
        self.assertEqual(checkin.json()["checkin_location_id"], 1)
        record_id = checkin.json()["time_record_id"]
        checkout = self.client.patch(
            f"/api/time-records/{record_id}", headers=headers,
            json={
                "updated_by": "036259", "checkout": "17:00",
                "current_latitude": 13.766331, "current_longitude": 100.511762,
            },
        )
        self.assertEqual(checkout.status_code, 200, checkout.text)
        self.assertEqual(checkout.json()["checkout_location_id"], 2)
        detail_response = self.client.get(f"/api/attendance/personal/records/{record_id}", headers=headers)
        self.assertEqual(detail_response.status_code, 200, detail_response.text)
        detail = detail_response.json()
        self.assertEqual(detail["checkin_location"]["location_id"], 1)
        self.assertEqual(detail["checkout_location"]["location_id"], 2)
        self.assertEqual(len(detail["checkout_events"]), 1)
        self.assertEqual(detail["checkout_events"][0]["checkout_location"]["location_id"], 2)
        context = self.client.get("/api/attendance/context", headers=headers)
        self.assertEqual(context.status_code, 200, context.text)
        self.assertEqual(context.json()["checkin_record_location"]["location_id"], 1)
        self.assertEqual(context.json()["checkout_record_location"]["location_id"], 2)
        self.assertEqual(context.json()["checkin_lat"], 13.756331)
        self.assertEqual(context.json()["checkout_lng"], 100.511762)
        events = self._event_rows()
        self.assertEqual(len(events), 2)
        self.assertEqual({row[1] for row in events}, {"ALLOW"})
        self.assertEqual({row[2:] for row in events}, {(999, "TEST-PA", "TEST-SCOPE")})
        with sqlite3.connect(self.engine.url.database) as database:
            detail = json.loads(database.execute(
                "SELECT details_json FROM at_action_logs WHERE actor_employee_code='036259' AND action_code='attendance.checkin' ORDER BY occurred_at,event_id LIMIT 1"
            ).fetchone()[0])
            employee = database.execute("SELECT first_name,last_name FROM employees WHERE employee_code='036259'").fetchone()
        self.assertEqual(detail["actor_name_at_event"], f"{employee[0]} {employee[1]}".strip())
        self.assertEqual((detail["policy_code_at_event"], detail["policy_name_at_event"], detail["policy_version_at_event"]), ("TEST-ATTENDANCE", "Test attendance", 1))

    def test_inactive_policy_denies_and_records_event(self):
        with self.session_factory.begin() as session:
            session.connection().exec_driver_sql("UPDATE at_policies SET status='SUSPENDED' WHERE policy_id=999")
        headers = self._login()
        self.assertEqual(self._event_rows(), [])
        response = self._checkin(headers)
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(self._event_rows()[0][1], "DENY")

    def test_expired_assignment_denies(self):
        headers = self._login()
        with self.session_factory.begin() as session:
            session.connection().exec_driver_sql(
                "UPDATE at_policy_assignments SET effective_to=? WHERE assignment_id='TEST-PA'",
                ((self.today - timedelta(days=1)).isoformat(),),
            )
        self.assertEqual(self._checkin(headers).status_code, 403)

    def test_inactive_authority_denies(self):
        headers = self._login()
        with self.session_factory.begin() as session:
            session.connection().exec_driver_sql("UPDATE at_authority SET active=0 WHERE auth_id='TEST-SCOPE'")
        self.assertEqual(self._checkin(headers).status_code, 403)

    def test_wrong_target_scope_denies(self):
        headers = self._login()
        with self.session_factory.begin() as session:
            session.connection().exec_driver_sql(
                "UPDATE at_authority SET scope_json=? WHERE auth_id='TEST-SCOPE'",
                ('{"ids":["ADM001"]}',),
            )
        self.assertEqual(self._checkin(headers).status_code, 403)

    def test_wrong_assignment_recipient_denies(self):
        headers = self._login()
        with self.session_factory.begin() as session:
            session.connection().exec_driver_sql(
                "UPDATE at_policy_assignments SET subject_id='ADM001' WHERE assignment_id='TEST-PA'"
            )
        self.assertEqual(self._checkin(headers).status_code, 403)

    def test_suspended_assignment_denies(self):
        headers = self._login()
        with self.session_factory.begin() as session:
            session.connection().exec_driver_sql(
                "UPDATE at_policy_assignments SET status='SUSPENDED' WHERE assignment_id='TEST-PA'"
            )
        self.assertEqual(self._checkin(headers).status_code, 403)

    def test_inactive_action_denies(self):
        headers = self._login()
        with self.session_factory.begin() as session:
            session.connection().exec_driver_sql(
                "UPDATE at_action_registry SET is_active=0 WHERE action_code='attendance.checkin'"
            )
        self.assertEqual(self._checkin(headers).status_code, 403)

    def test_unimplemented_shift_condition_fails_closed(self):
        headers = self._login()
        with self.session_factory.begin() as session:
            session.connection().exec_driver_sql(
                "UPDATE at_policies SET rules_json=? WHERE policy_id=999",
                ('{"grants":[{"resource":"attendance","actions":["checkin"]}],"conditions":{"shift_start":"08:00"}}',),
            )
        self.assertEqual(self._checkin(headers).status_code, 403)

    def test_required_approval_blocks_execution(self):
        headers = self._login()
        with self.session_factory.begin() as session:
            session.connection().exec_driver_sql(
                "UPDATE at_action_registry SET default_approval='REQUIRED' WHERE action_code='attendance.checkin'"
            )
        response = self._checkin(headers)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self._event_rows()[0][1], "REQUIRE_APPROVAL")

    def test_outside_geofence_denies_and_records_event(self):
        headers = self._login()
        response = self._checkin(headers, 13.800000, 100.550000)
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(self._event_rows()[0][1], "DENY")

    def test_any_active_site_accepts_employee_inside_its_geofence(self):
        headers = self._login()
        response = self._checkin(headers, 13.766331, 100.511762)
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["checkin_location_id"], 2)

    def test_assigned_checkin_and_checkout_sites_are_enforced(self):
        with self.session_factory.begin() as session:
            session.connection().exec_driver_sql(
                """INSERT INTO at_schedule_assignment
                (target_scope,target_id,schedule_id,checkin_location_type,checkin_location_id,checkout_location_type,checkout_location_id,effective_from,created_by)
                VALUES ('EMPLOYEE','036259',900,'REGISTERED',1,'REGISTERED',2,?,'ADM001')""",
                (self.today.isoformat(),),
            )
        headers = self._login()
        self.assertEqual(self._checkin(headers, 13.766331, 100.511762).status_code, 400)
        checkin = self._checkin(headers)
        self.assertEqual(checkin.status_code, 201, checkin.text)
        record_id = checkin.json()["time_record_id"]
        checkout_payload = {
            "updated_by": "036259", "checkout": "17:00",
            "current_latitude": 13.756331, "current_longitude": 100.501762,
        }
        self.assertEqual(self.client.patch(f"/api/time-records/{record_id}", headers=headers, json=checkout_payload).status_code, 400)
        checkout_payload.update(current_latitude=13.766331, current_longitude=100.511762)
        checkout = self.client.patch(f"/api/time-records/{record_id}", headers=headers, json=checkout_payload)
        self.assertEqual(checkout.status_code, 200, checkout.text)
        self.assertEqual(checkout.json()["checkout_location_id"], 2)

    def test_wfh_override_uses_its_own_site(self):
        with self.session_factory.begin() as session:
            session.connection().exec_driver_sql(
                "INSERT INTO at_schedule (schedule_id,schedule_code,schedule_name,created_by) VALUES (901,'TEST-WFH-SITE','Test WFH site','ADM001')"
            )
            session.connection().exec_driver_sql(
                "INSERT INTO at_attendance_schedule_item (schedule_id,sequence_no,match_type,shift_id,weekday,day_type,work_mode) VALUES (901,?,'WEEKDAY',1,?,'WORK','WFH')",
                (self.today.isoweekday(), self.today.isoweekday()),
            )
            session.connection().exec_driver_sql(
                """INSERT INTO at_schedule_assignment
                (target_scope,target_id,schedule_id,effective_from,effective_to,checkin_location_type,
                 checkin_location_id,checkout_location_type,checkout_location_id,created_by)
                VALUES ('EMPLOYEE','036259',901,?,?,'REGISTERED',2,'REGISTERED',2,'ADM001')""",
                (self.today.isoformat(), self.today.isoformat()),
            )
        headers = self._login()
        self.assertEqual(self._checkin(headers).status_code, 400)
        checkin = self._checkin(headers, 13.766331, 100.511762)
        self.assertEqual(checkin.status_code, 201, checkin.text)
        self.assertEqual(checkin.json()["checkin_location_id"], 2)

    def test_registered_checkin_and_unregistered_checkout_record_different_types(self):
        with self.session_factory.begin() as session:
            session.connection().exec_driver_sql(
                "INSERT INTO at_schedule (schedule_id,schedule_code,schedule_name,created_by) VALUES (902,'TEST-MIXED','Test mixed locations','ADM001')"
            )
            session.connection().exec_driver_sql(
                "INSERT INTO at_attendance_schedule_item (schedule_id,sequence_no,match_type,shift_id,weekday,day_type,work_mode) VALUES (902,?,'WEEKDAY',1,?,'WORK','ONSITE')",
                (self.today.isoweekday(), self.today.isoweekday()),
            )
            session.connection().exec_driver_sql(
                """INSERT INTO at_schedule_assignment
                (target_scope,target_id,schedule_id,effective_from,effective_to,
                 checkin_location_type,checkout_location_type,checkin_location_id,created_by)
                VALUES ('EMPLOYEE','036259',902,?,?,'REGISTERED','UNREGISTERED',1,'ADM001')""",
                (self.today.isoformat(), self.today.isoformat()),
            )
        headers = self._login()
        checkin = self._checkin(headers)
        self.assertEqual(checkin.status_code, 201, checkin.text)
        self.assertEqual(checkin.json()["checkin_location_type"], "REGISTERED")
        record_id = checkin.json()["time_record_id"]
        checkout_payload = {
            "updated_by": "036259", "checkout": "17:00",
            "current_latitude": 13.800000, "current_longitude": 100.550000,
            "checkout_remark": "Client visit",
        }
        self.assertEqual(self.client.patch(f"/api/time-records/{record_id}", headers=headers, json=checkout_payload).status_code, 400)
        checkout_payload["images_checkout_1"] = "data:image/jpeg;base64,test"
        with patch("app.services.time_record.ImageStorageService.save_time_record_image", return_value="/uploads/time_record/test/checkout.jpg"):
            checkout = self.client.patch(f"/api/time-records/{record_id}", headers=headers, json=checkout_payload)
        self.assertEqual(checkout.status_code, 200, checkout.text)
        self.assertEqual((checkout.json()["checkin_location_type"], checkout.json()["checkout_location_type"]), ("REGISTERED", "UNREGISTERED"))
        self.assertIsNone(checkout.json()["checkout_location_id"])
        self.assertEqual(checkout.json()["checkout_remark"], "Client visit")
        report = self.client.get("/api/attendance/records", headers=headers)
        self.assertEqual(report.status_code, 200, report.text)
        reported_record = next(row for row in report.json()["records"] if row["time_record_id"] == record_id)
        self.assertEqual(reported_record["checkout_location_name"], "สถานที่นอกระบบ")

    def test_unregistered_wfh_checkin_requires_evidence(self):
        with self.session_factory.begin() as session:
            session.connection().exec_driver_sql(
                "INSERT INTO at_schedule (schedule_id,schedule_code,schedule_name,created_by) VALUES (903,'TEST-WFH-UNREG','Test unregistered WFH','ADM001')"
            )
            session.connection().exec_driver_sql(
                "INSERT INTO at_attendance_schedule_item (schedule_id,sequence_no,match_type,shift_id,weekday,day_type,work_mode) VALUES (903,?,'WEEKDAY',1,?,'WORK','WFH')",
                (self.today.isoweekday(), self.today.isoweekday()),
            )
            session.connection().exec_driver_sql(
                """INSERT INTO at_schedule_assignment
                (target_scope,target_id,schedule_id,effective_from,effective_to,
                 checkin_location_type,checkout_location_type,reason,created_by)
                VALUES ('EMPLOYEE','036259',903,?,?,'UNREGISTERED','UNREGISTERED','Working from home','ADM001')""",
                (self.today.isoformat(), self.today.isoformat()),
            )
        headers = self._login()
        self.assertEqual(self._checkin(headers).status_code, 400)
        with patch("app.services.time_record.ImageStorageService.save_time_record_image", return_value="/uploads/time_record/test/checkin.jpg"):
            checkin = self.client.post("/api/time-records/", headers=headers, json={
                "employee_code": "036259", "created_by": "036259",
                "work_date": self.today.isoformat(), "checkin": "08:00",
                "current_latitude": 13.800000, "current_longitude": 100.550000,
                "images_checkin_1": "data:image/jpeg;base64,test",
            })
        self.assertEqual(checkin.status_code, 201, checkin.text)
        self.assertEqual(checkin.json()["checkin_location_type"], "UNREGISTERED")
        self.assertIsNone(checkin.json()["checkin_location_id"])
        self.assertEqual(checkin.json()["checkin_remark"], "Working from home")

    def test_unassigned_shift_denies(self):
        headers = self._login()
        with self.session_factory.begin() as session:
            session.connection().exec_driver_sql(
                "UPDATE at_schedule_assignment SET is_active=0 WHERE target_scope='EMPLOYEE' AND target_id='036259'"
            )
        self.assertEqual(self._checkin(headers).status_code, 403)

    def test_outside_configured_checkin_window_denies(self):
        headers = self._login()
        response = self.client.post(
            "/api/time-records/", headers=headers,
            json={
                "employee_code": "036259", "created_by": "036259",
                "work_date": self.today.isoformat(), "checkin": "12:01",
                "current_latitude": 13.756331, "current_longitude": 100.501762,
            },
        )
        self.assertEqual(response.status_code, 400, response.text)

    def test_duplicate_open_checkin_denies(self):
        headers = self._login()
        self.assertEqual(self._checkin(headers).status_code, 201)
        duplicate = self._checkin(headers)
        self.assertEqual(duplicate.status_code, 409, duplicate.text)
        self.assertEqual([row[1] for row in self._event_rows()].count("DENY"), 1)

    def test_checkout_before_checkin_denies(self):
        headers = self._login()
        checkin = self._checkin(headers)
        self.assertEqual(checkin.status_code, 201, checkin.text)
        record_id = checkin.json()["time_record_id"]
        response = self.client.patch(
            f"/api/time-records/{record_id}", headers=headers,
            json={
                "updated_by": "036259",
                "checkout": f"{self.today.isoformat()} 07:59:00",
                "current_latitude": 13.756331,
                "current_longitude": 100.501762,
            },
        )
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual([row[1] for row in self._event_rows()].count("DENY"), 1)
