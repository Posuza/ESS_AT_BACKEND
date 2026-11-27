"""Position hierarchy visibility is independent of action policy assignments."""
from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core import get_db
from app.core.db.engine import get_db as wrapped_get_db
from app.core.security.security import create_access_token
from app.main import app
from app.models.attendance_schedule import AttendanceSchedule, AttendanceScheduleAssignment, AttendanceScheduleItem
from app.models.shift import Shift
from app.models.employees import Employees
from app.models.positions import Position
from app.services.management_scope import resolve_management_scope, visible_management_employee_codes


ROOT = Path(__file__).resolve().parents[2]


class TestManagementScope(TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        db_path = Path(self.temp.name) / "management.db"
        with sqlite3.connect(ROOT / "database/guts_ess_dev.db") as source, sqlite3.connect(db_path) as target:
            source.backup(target)
            columns = {row[1] for row in target.execute("PRAGMA table_info(positions)")}
            if "position_level" not in columns:
                target.executescript((ROOT / "migrations/20261112_management_positions_sqlite.sql").read_text())
        self.engine = create_engine(f"sqlite:///{db_path}")
        self.sessions = sessionmaker(bind=self.engine)

        def override_db():
            with self.sessions() as session:
                yield session

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[wrapped_get_db] = override_db
        self.client = TestClient(app)

    def tearDown(self) -> None:
        self.client.close()
        app.dependency_overrides.clear()
        self.engine.dispose()
        self.temp.cleanup()

    def _headers(self, code: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {create_access_token(code)}"}

    def test_director_sees_lower_levels_in_own_department_only(self) -> None:
        with self.sessions() as db:
            director = db.get(Employees, "622057")
            visible = set(visible_management_employee_codes(db, director))
        self.assertIn("680708", visible)  # staff in department 9
        self.assertNotIn("520254", visible)  # district manager in another department of field 3
        self.assertNotIn("480167", visible)  # district manager in field 4
        self.assertNotIn("622057", visible)

    def test_division_manager_cannot_see_peer_or_other_division(self) -> None:
        with self.sessions() as db:
            manager = db.get(Employees, "520254")
            visible = set(visible_management_employee_codes(db, manager))
        self.assertIn("500173", visible)  # patrol head, same division
        self.assertNotIn("622062", visible)  # same-level manager, another division
        self.assertNotIn("510236", visible)  # patrol head, another division

    def test_hr_admin_independent_and_nonmanager_denied(self) -> None:
        with self.sessions() as db:
            hr = db.get(Employees, "DHR001")
            admin = db.get(Employees, "ADM001")
            worker = db.get(Employees, "DUS001")
            self.assertEqual(resolve_management_scope(db, hr).kind, "ALL")
            self.assertEqual(resolve_management_scope(db, admin).kind, "ALL")
            self.assertIsNone(resolve_management_scope(db, worker))
            self.assertIn("480167", visible_management_employee_codes(db, hr))
            self.assertEqual(visible_management_employee_codes(db, worker), [])

    def test_hr_directory_lists_all_departments_and_positions(self) -> None:
        response = self.client.get("/api/hr/workspace", headers=self._headers("DHR001"))
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        codes = {employee["employee_code"] for employee in data["employees"]}
        self.assertIn("DHR001", codes)
        self.assertIn("680708", codes)
        self.assertIn("480167", codes)
        self.assertTrue(data["fields"])
        self.assertTrue(data["positions"])
        self.assertTrue(all("field_id" in item and "position_id" in item for item in data["employees"]))
        detail = self.client.get("/api/hr/employees/480167", headers=self._headers("DHR001"))
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(
            self.client.get("/api/hr/workspace", headers=self._headers("622057")).status_code,
            403,
        )

    def test_team_schedule_workspace_uses_manager_scope(self) -> None:
        response = self.client.get("/api/team-schedules/workspace", headers=self._headers("622057"))
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        codes = {employee["employee_code"] for employee in data["employees"]}
        self.assertIn("680708", codes)
        self.assertNotIn("520254", codes)
        self.assertNotIn("480167", codes)
        self.assertEqual(
            self.client.get("/api/team-schedules/workspace", headers=self._headers("DUS001")).status_code,
            403,
        )

    def test_inactive_position_grant_fails_closed(self) -> None:
        with self.sessions() as db:
            position = db.get(Position, 1)
            position.is_management = False
            db.flush()
            director = db.get(Employees, "622057")
            self.assertEqual(visible_management_employee_codes(db, director), [])

    def test_management_routes_share_scope(self) -> None:
        headers = self._headers("622057")
        overview = self.client.get("/api/management/overview", headers=headers)
        self.assertEqual(overview.status_code, 200, overview.text)
        codes = {item["employee_code"] for item in overview.json()["employees"]}
        self.assertIn("680708", codes)
        self.assertNotIn("520254", codes)
        self.assertNotIn("480167", codes)

        readiness = self.client.get("/api/management/readiness", headers=headers)
        self.assertEqual(readiness.status_code, 200, readiness.text)
        ready_codes = {item["employee_code"] for item in readiness.json()["employees"]}
        self.assertEqual(ready_codes, codes | {"622057"})

        records = self.client.get("/api/attendance/management/records", headers=headers)
        self.assertEqual(records.status_code, 200, records.text)
        self.assertTrue({item["employee_code"] for item in records.json()["records"]} <= codes)

    def test_hr_attendance_reaches_staff_outside_manager_scope(self) -> None:
        path = "/api/attendance/management/records"
        hr = self.client.get(path, headers=self._headers("DHR001"))
        manager = self.client.get(path, headers=self._headers("622057"))
        self.assertEqual(hr.status_code, 200, hr.text)
        self.assertEqual(manager.status_code, 200, manager.text)
        manager_codes = {item["employee_code"] for item in manager.json()["records"]}
        outside = next(
            item for item in hr.json()["records"]
            if item["employee_code"] not in manager_codes and item["employee_code"] != "622057"
        )
        detail_path = f"{path}/{outside['time_record_id']}"
        self.assertEqual(self.client.get(detail_path, headers=self._headers("DHR001")).status_code, 200)
        self.assertEqual(self.client.get(detail_path, headers=self._headers("622057")).status_code, 403)
        self.assertEqual(self.client.get(path, headers=self._headers("DUS001")).status_code, 403)

    def test_valid_manager_with_no_subordinates_gets_empty_results(self) -> None:
        with sqlite3.connect(self.engine.url.database) as database:
            database.execute("UPDATE employees SET division_id=999 WHERE employee_code='DMG001'")
        with self.sessions() as db:
            self.assertEqual(visible_management_employee_codes(db, db.get(Employees, "DMG001")), [])
        headers = self._headers("DMG001")
        for path, key in (
            ("/api/management/overview", "employees"),
            ("/api/attendance/management/records", "records"),
        ):
            response = self.client.get(path, headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()[key], [], path)
        readiness = self.client.get("/api/management/readiness", headers=headers)
        self.assertEqual(readiness.status_code, 200, readiness.text)
        self.assertEqual(
            {item["employee_code"] for item in readiness.json()["employees"]},
            {"DMG001"},
        )

    def test_only_admin_can_configure_position_scope(self) -> None:
        path = "/api/admin/positions/7/management"
        payload = {"position_level": 3, "is_management": True, "management_scope": "FIELD"}
        forbidden = self.client.patch(path, json=payload, headers=self._headers("DHR001"))
        self.assertEqual(forbidden.status_code, 403, forbidden.text)

        invalid = self.client.patch(path, json={**payload, "management_scope": None}, headers=self._headers("ADM001"))
        self.assertEqual(invalid.status_code, 422, invalid.text)

        response = self.client.patch(path, json=payload, headers=self._headers("ADM001"))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["management_scope"], "FIELD")
        with sqlite3.connect(self.engine.url.database) as database:
            action = database.execute("SELECT action FROM audit_logs ORDER BY log_id DESC LIMIT 1").fetchone()[0]
        self.assertIn("position_management_update", action)

    def test_login_exposes_server_management_capability(self) -> None:
        for code, expected in (("DHR001", True), ("DUS001", False)):
            response = self.client.post(
                "/api/auth/login", json={"employee_code": code, "password": "Demo01"},
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIs(response.json()["employee"]["can_manage"], expected)

    def test_admin_and_super_admin_login_require_matching_role(self) -> None:
        with self.sessions() as db:
            db.get(Employees, "ADM001").password = "Demo01"
            db.commit()
        cases = (
            ("/api/auth/admin/login", "DAD001", 200),
            ("/api/auth/admin/login", "ADM001", 403),
            ("/api/auth/super-admin/login", "ADM001", 200),
            ("/api/auth/super-admin/login", "DAD001", 403),
            ("/api/auth/admin/login", "DHR001", 403),
            ("/api/auth/super-admin/login", "DHR001", 403),
        )
        for path, code, expected in cases:
            with self.subTest(path=path, code=code):
                response = self.client.post(
                    path, json={"employee_code": code, "password": "Demo01"},
                )
                self.assertEqual(response.status_code, expected, response.text)

    def test_capability_refresh_distinguishes_director_from_staff(self) -> None:
        path = "/api/auth/management-capability"
        self.assertEqual(self.client.get(path).status_code, 401)
        director = self.client.get(path, headers=self._headers("622057"))
        staff = self.client.get(path, headers=self._headers("680708"))
        self.assertEqual(director.status_code, 200, director.text)
        self.assertEqual(staff.status_code, 200, staff.text)
        self.assertIs(director.json()["can_manage"], True)
        self.assertIs(staff.json()["can_manage"], False)

    def test_individual_report_matches_personal_schedule_report(self) -> None:
        # Use a dedicated schedule so the test does not depend on demo assignments.
        with self.sessions() as db:
            shift = db.scalar(select(Shift).order_by(Shift.shift_id))
            schedule = AttendanceSchedule(schedule_code="TEST-SINGLE", schedule_name="Single report", created_by="ADM001")
            db.add(schedule)
            db.flush()
            for weekday in range(1, 8):
                off = weekday == 7
                db.add(AttendanceScheduleItem(
                    schedule_id=schedule.schedule_id, sequence_no=weekday,
                    match_type="WEEKDAY", weekday=weekday, day_type="OFF" if off else "WORK",
                    shift_id=None if off else shift.shift_id, work_mode=None if off else "ONSITE",
                ))
            db.add(AttendanceScheduleAssignment(
                target_scope="EMPLOYEE", target_id="DHR001", schedule_id=schedule.schedule_id,
                effective_from=date(2026, 11, 1), effective_to=date(2026, 11, 30),
                checkin_location_type="UNREGISTERED", checkout_location_type="UNREGISTERED",
                priority=9999, created_by="ADM001",
            ))
            db.commit()
        dates = "?from_date=2026-11-01&to_date=2026-11-30"
        personal = self.client.get("/api/attendance/personal/records" + dates, headers=self._headers("DHR001"))
        managed = self.client.get("/api/attendance/management/employees/DHR001/records" + dates, headers=self._headers("ADM001"))
        self.assertEqual(personal.status_code, 200, personal.text)
        self.assertEqual(managed.status_code, 200, managed.text)
        report = managed.json()
        self.assertEqual(report["actor"], "ADM001")
        self.assertEqual(report["records"], personal.json()["records"])
        rows = report["records"]
        self.assertEqual({row["employee_code"] for row in rows}, {"DHR001"})
        self.assertEqual(len({row["work_date"] for row in rows}), 30)
        self.assertTrue(any(row["source"] == "ATTENDANCE" for row in rows))
        self.assertTrue(any(row["source"] == "SCHEDULE" and row["day_type"] == "WORK" for row in rows))
        self.assertTrue(any(row["source"] == "SCHEDULE" and row["day_type"] == "OFF" for row in rows))

    def test_individual_schedule_report_enforces_management_scope(self) -> None:
        path = "/api/attendance/management/employees/680708/records?from_date=2026-11-01&to_date=2026-11-30"
        allowed = self.client.get(path, headers=self._headers("622057"))
        self.assertEqual(allowed.status_code, 200, allowed.text)
        self.assertTrue(all(row["employee_code"] == "680708" for row in allowed.json()["records"]))
        self.assertEqual(self.client.get(path.replace("680708", "520254"), headers=self._headers("622057")).status_code, 403)
        self.assertEqual(self.client.get(path, headers=self._headers("DUS001")).status_code, 403)
        self.assertEqual(self.client.get(path).status_code, 401)

    def test_individual_schedule_report_validates_dates(self) -> None:
        path = "/api/attendance/management/employees/680708/records"
        headers = self._headers("622057")
        self.assertEqual(self.client.get(path, headers=headers).status_code, 422)
        for dates in ("?from_date=2026-11-30&to_date=2026-11-01", "?from_date=2025-01-01&to_date=2026-11-30"):
            response = self.client.get(path + dates, headers=headers)
            self.assertEqual(response.status_code, 400, response.text)

    def _prepare_hr_team(self) -> None:
        from runpy import run_path
        seed = run_path(str(ROOT / "database/seed_hr_hierarchy.py"))["seed"]
        seed(Path(self.engine.url.database))
        with self.sessions() as db:
            for original, code, outside in (("DHR003", "THR005", False), ("DHR004", "THR006", False), ("DHR001", "THR007", True)):
                template = db.get(Employees, original)
                values = {column.name: getattr(template, column.name) for column in Employees.__table__.columns}
                values.update(employee_code=code, email=None)
                if outside:
                    values.update(field_id=3, department_id=9, division_id=91)
                db.add(Employees(**values))
            db.commit()

    def test_hr_position_capability_is_separate_from_hr_role(self) -> None:
        self._prepare_hr_team()
        for code, expected in (("DHR001", False), ("DHR002", False), ("DHR003", True), ("DHR004", True)):
            response = self.client.get("/api/auth/management-capability", headers=self._headers(code))
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()["can_manage"])
            self.assertEqual(response.json()["can_manage_team"], expected)
            login = self.client.post("/api/auth/login", json={"employee_code": code, "password": "Demo01"})
            self.assertEqual(login.status_code, 200, login.text)
            self.assertEqual(login.json()["employee"]["can_manage_team"], expected)

    def test_hr_team_overview_filters_department_and_position_level(self) -> None:
        self._prepare_hr_team()
        for code, included, excluded in (
            ("DHR003", {"DHR001", "DHR002"}, {"DHR003", "DHR004", "THR005", "THR006", "THR007", "680708"}),
            ("DHR004", {"DHR001", "DHR002", "DHR003", "THR005"}, {"DHR004", "THR006", "THR007", "680708"}),
        ):
            response = self.client.get("/api/management/overview?team_only=true", headers=self._headers(code))
            self.assertEqual(response.status_code, 200, response.text)
            codes = {row["employee_code"] for row in response.json()["employees"]}
            self.assertTrue(included <= codes, codes)
            self.assertFalse(excluded & codes, codes)
        # HR administration retains its separate company-wide report.
        hr = self.client.get("/api/management/overview", headers=self._headers("DHR003"))
        self.assertIn("680708", {row["employee_code"] for row in hr.json()["employees"]})

    def test_hr_team_reports_reject_peers_superiors_and_other_departments(self) -> None:
        self._prepare_hr_team()
        headers = self._headers("DHR003")
        dates = "from_date=2026-11-01&to_date=2026-11-30&team_only=true"
        path = "/api/attendance/management/employees/"
        allowed = self.client.get(path + "DHR001/records?" + dates, headers=headers)
        self.assertEqual(allowed.status_code, 200, allowed.text)
        for code in ("DHR004", "THR005", "THR007", "680708"):
            self.assertEqual(self.client.get(path + code + "/records?" + dates, headers=headers).status_code, 403)
        records = self.client.get("/api/attendance/management/records?" + dates, headers=headers)
        self.assertEqual(records.status_code, 200, records.text)
        self.assertTrue({row["employee_code"] for row in records.json()["records"]} <= {"DHR001", "DHR002", "DAD001"})
        readiness = self.client.get("/api/management/readiness?team_only=true&work_date=2026-11-10", headers=headers)
        self.assertEqual(readiness.status_code, 200, readiness.text)
        self.assertTrue({row["employee_code"] for row in readiness.json()["employees"]} <= {"DHR001", "DHR002", "DAD001", "DHR003"})
        detail = self.client.get("/api/management/readiness/DHR004/details?team_only=true&work_date=2026-11-10", headers=headers)
        self.assertEqual(detail.status_code, 403)
        outside_record = self.client.get("/api/attendance/management/records", headers=headers).json()["records"]
        outside_record = next(row for row in outside_record if row["employee_code"] == "680708")
        detail = self.client.get(f"/api/attendance/management/records/{outside_record['time_record_id']}?team_only=true", headers=headers)
        self.assertEqual(detail.status_code, 403)

    def test_hr_officers_and_inactive_managers_cannot_use_team_endpoints(self) -> None:
        self._prepare_hr_team()
        paths = ("/api/management/overview?team_only=true", "/api/management/readiness?team_only=true", "/api/attendance/management/records?team_only=true")
        for code in ("DHR001", "DHR002"):
            for path in paths:
                response = self.client.get(path, headers=self._headers(code))
                self.assertEqual(response.status_code, 403, response.text)
        with self.sessions() as db:
            db.get(Position, db.get(Employees, "DHR003").position_id).is_active = False
            db.commit()
        response = self.client.get("/api/auth/management-capability", headers=self._headers("DHR003"))
        self.assertFalse(response.json()["can_manage_team"])
        self.assertEqual(self.client.get(paths[0], headers=self._headers("DHR003")).status_code, 403)

    def test_readiness_database_pagination_counts_and_hydrates_only_one_page(self) -> None:
        from unittest.mock import patch
        from app.services.work_readiness_list import build_readiness_list
        path = "/api/management/readiness?work_date=2026-11-10"
        headers = self._headers("DHR001")
        with patch("app.services.work_readiness_list.build_readiness_list", wraps=build_readiness_list) as hydrate:
            first = self.client.get(path, headers=headers)
            self.assertEqual(first.status_code, 200, first.text)
            result = first.json()
            self.assertEqual(len(result["employees"]), 20)
            self.assertEqual(result["page_size"], 20)
            self.assertEqual(len(hydrate.call_args.args[1]), 20)
        self.assertGreater(result["total"], 20)
        seen = {row["employee_code"] for row in result["employees"]}
        for page in range(2, (result["total"] + 19) // 20 + 1):
            response = self.client.get(path + f"&page={page}", headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            batch = response.json()
            self.assertEqual(batch["total"], result["total"])
            self.assertLessEqual(len(batch["employees"]), 20)
            codes = {row["employee_code"] for row in batch["employees"]}
            self.assertFalse(codes & seen)
            seen.update(codes)
        self.assertEqual(len(seen), result["total"])
        last = self.client.get(path + "&page=9999", headers=headers).json()
        self.assertEqual(last["page"], (result["total"] + 19) // 20)
        large = self.client.get(path + "&page_size=50", headers=headers).json()
        self.assertEqual(len(large["employees"]), min(50, result["total"]))
        self.assertEqual(large["filter_options"], result["filter_options"])
        for invalid in ("&page=0", "&page_size=0", "&page_size=101", "&status=invalid"):
            self.assertEqual(self.client.get(path + invalid, headers=headers).status_code, 422)

    def test_readiness_filters_apply_before_pagination_and_total(self) -> None:
        path = "/api/management/readiness"
        headers = self._headers("DHR001")
        params = {"work_date": "2026-11-10", "search": "680708", "page_size": 20}
        response = self.client.get(path, params=params, headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["employees"][0]["employee_code"], "680708")
        name = result["employees"][0]["first_name"] + " " + result["employees"][0]["last_name"]
        named = self.client.get(path, params={**params, "search": name}, headers=headers).json()
        self.assertIn("680708", {row["employee_code"] for row in named["employees"]})
        empty = self.client.get(path, params={**params, "search": "no such employee"}, headers=headers).json()
        self.assertEqual(empty["total"], 0)
        self.assertEqual(empty["employees"], [])
        self.assertEqual(empty["page"], 1)
        options = self.client.get(path, params={"work_date": "2026-11-10"}, headers=headers).json()["filter_options"]
        self.assertGreater(len(options["department_name"]), 1)
        department = result["employees"][0]["department_name"]
        narrowed = self.client.get(path, params={**params, "search": "", "department_name": department}, headers=headers).json()
        self.assertTrue(all(row["department_name"] == department for row in narrowed["employees"]))
        with sqlite3.connect(self.engine.url.database) as db:
            db.execute("DELETE FROM at_work_readiness WHERE employee_code='680708' AND work_date='2026-11-10'")
            for state in ("READY", "NOT_READY"):
                db.execute("INSERT INTO at_work_readiness (employee_code,work_date,status,created_by,created_at) VALUES ('680708','2026-11-10',?,'680708','2026-11-10 08:00:00')", (state,))
        latest = self.client.get(path, params={**params, "status": "not_ready"}, headers=headers).json()
        self.assertEqual(latest["total"], 1)
        earlier = self.client.get(path, params={**params, "status": "ready"}, headers=headers).json()
        self.assertEqual(earlier["total"], 0)
        for user_path in ("/api/attendance/readiness-list", "/api/management/readiness?team_only=true"):
            data = self.client.get(user_path, params={"page_size": 1, "work_date": "2026-11-10"}, headers=self._headers("622057")).json()
            self.assertLessEqual(len(data["employees"]), 1)
            self.assertGreaterEqual(data["total"], len(data["employees"]))

    def test_attendance_summary_pages_and_counts_more_than_500_punches(self) -> None:
        with sqlite3.connect(self.engine.url.database) as db:
            db.executemany("INSERT INTO at_time_record(employee_code,work_date,created_by,checkin,checkout) VALUES ('680708','2026-11-10','680708','2026-11-10 08:00:00','2026-11-10 17:00:00')", [() for _ in range(601)])
            expected = db.execute("SELECT count(*),count(distinct work_date),max(work_date) FROM at_time_record WHERE employee_code='680708' AND work_date BETWEEN '2026-11-01' AND '2026-11-30'").fetchone()
        path = "/api/attendance/management/summary"
        params = {"from_date":"2026-11-01","to_date":"2026-11-30"}
        headers = self._headers("DHR001")
        first = self.client.get(path,params=params,headers=headers)
        self.assertEqual(first.status_code,200,first.text)
        report = first.json()
        self.assertEqual(len(report["items"]),20)
        self.assertNotIn("records",report)
        codes = {row["employee"]["employee_code"] for row in report["items"]}
        for page in range(2,(report["total"]+19)//20+1):
            batch = self.client.get(path,params={**params,"page":page},headers=headers).json()
            current = {row["employee"]["employee_code"] for row in batch["items"]}
            self.assertFalse(current & codes)
            codes |= current
            self.assertLessEqual(len(batch["items"]),20)
            self.assertEqual(batch["total"],report["total"])
        self.assertEqual(len(codes),report["total"])
        found = self.client.get(path,params={**params,"search":"680708"},headers=headers).json()
        self.assertEqual(found["total"],1)
        row=found["items"][0]
        self.assertEqual((row["count"],row["days"],row["latest"]),expected)
        self.assertGreater(row["count"],500)
        self.assertEqual(found["filter_options"],report["filter_options"])
        empty=self.client.get(path,params={**params,"search":"NO-EMPLOYEE"},headers=headers).json()
        self.assertEqual(empty["total"],0)
        last=self.client.get(path,params={**params,"page":9999},headers=headers).json()
        self.assertEqual(last["page"],(report["total"]+19)//20)
        for change in ({"page":0},{"page_size":101},{"status":"invalid"}):
            self.assertEqual(self.client.get(path,params={**params,**change},headers=headers).status_code,422)

    def test_attendance_summary_scope_and_timing_filters(self) -> None:
        self._prepare_hr_team()
        path="/api/attendance/management/summary"
        params={"from_date":"2026-11-01","to_date":"2026-11-30","team_only":True}
        team=self.client.get(path,params=params,headers=self._headers("DHR003"))
        self.assertEqual(team.status_code,200,team.text)
        self.assertTrue({row["employee"]["employee_code"] for row in team.json()["items"]} <= {"DHR001","DHR002","DAD001"})
        self.assertEqual(self.client.get(path,params=params,headers=self._headers("DHR001")).status_code,403)
        self.assertEqual(self.client.get(path,params=params).status_code,401)
        self.assertEqual(self.client.get(path,params={**params,"team_only":False},headers=self._headers("DUS001")).status_code,403)
        for status in ("RECORDED","OPEN","LATE","EARLY","MISSING_PUNCH","ON_TIME","WFH"):
            response=self.client.get(path,params={**params,"team_only":False,"status":status},headers=self._headers("DHR001"))
            self.assertEqual(response.status_code,200,response.text)
            self.assertTrue(all(row["count"]>0 for row in response.json()["items"]))
        invalid=self.client.get(path,params={**params,"from_date":"2026-12-01"},headers=self._headers("DHR003"))
        self.assertEqual(invalid.status_code,422)

    def test_individual_history_uses_saved_schedule_identity_and_id_fallback(self) -> None:
        from unittest.mock import patch
        from types import SimpleNamespace
        with sqlite3.connect(self.engine.url.database) as db:
            assignment = db.execute("SELECT a.schedule_assign_id,a.schedule_id,s.schedule_name,a.effective_from,a.effective_to FROM at_schedule_assignment a JOIN at_schedule s ON s.schedule_id=a.schedule_id LIMIT 1").fetchone()
            known = db.execute("INSERT INTO at_time_record(employee_code,work_date,created_by,planned_schedule_assign_id,planned_schedule_id) VALUES ('DUS001','2026-11-15','DUS001',?,?)", assignment[:2]).lastrowid
            orphan = db.execute("INSERT INTO at_time_record(employee_code,work_date,created_by,planned_schedule_assign_id,planned_schedule_id) VALUES ('DUS001','2026-11-15','DUS001',999992,999991)").lastrowid
        path = "/api/attendance/management/employees/DUS001/records?from_date=2026-11-15&to_date=2026-11-15"
        changed_plan = SimpleNamespace(work_mode=None,day_type="WORK",schedule_assign_id=999998,schedule_id=999997)
        with patch("app.api.endpoints.user.attendance_records.resolve_attendance_plan", return_value=changed_plan):
            response = self.client.get(path,headers=self._headers("DHR001"))
        self.assertEqual(response.status_code,200,response.text)
        rows={row["time_record_id"]:row for row in response.json()["records"]}
        self.assertEqual(rows[known]["schedule_assign_id"],assignment[0])
        self.assertEqual(rows[known]["schedule_id"],assignment[1])
        self.assertEqual(rows[known]["schedule_name"],assignment[2])
        self.assertEqual(rows[known]["schedule_effective_from"],assignment[3])
        self.assertEqual(rows[known]["schedule_effective_to"],assignment[4])
        self.assertEqual(rows[orphan]["schedule_name"],"#999991")
        self.assertIsNone(rows[orphan]["schedule_effective_from"])
        self.assertIsNone(rows[orphan]["schedule_effective_to"])
        with sqlite3.connect(self.engine.url.database) as db:
            db.execute("UPDATE at_schedule SET schedule_name='' WHERE schedule_id=?",(assignment[1],))
        with patch("app.api.endpoints.user.attendance_records.resolve_attendance_plan",return_value=None):
            response=self.client.get(path,headers=self._headers("DHR001"))
        rows={row["time_record_id"]:row for row in response.json()["records"]}
        self.assertEqual(rows[known]["schedule_name"],f"#{assignment[1]}")

    def test_hr_readiness_detail_includes_linked_attendance_without_policy_grant(self) -> None:
        self._prepare_hr_team()
        with sqlite3.connect(self.engine.url.database) as db:
            saved = db.execute("SELECT time_record_id,checkin,checkout FROM at_time_record WHERE employee_code='622057' AND work_date='2026-11-18' ORDER BY time_record_id").fetchall()
            self.assertTrue(saved)
            checkout_ids = {row[0] for row in db.execute("SELECT c.id FROM at_time_checkout c JOIN at_time_record r ON r.time_record_id=c.time_record_id WHERE r.employee_code='622057' AND r.work_date='2026-11-18'")}
        path = "/api/management/readiness/622057/details?work_date=2026-11-18"
        for actor in ("DHR001","DHR002","DHR003","DHR004"):
            response = self.client.get(path,headers=self._headers(actor))
            self.assertEqual(response.status_code,200,response.text)
            report=response.json()
            self.assertTrue(report["attendance_access"])
            records=report["attendance_records"]
            self.assertEqual([(row["time_record_id"],row["checkin"],row["checkout"]) for row in records],saved)
            self.assertEqual({event["id"] for row in records for event in row["checkout_events"]},checkout_ids)
            other_date=self.client.get(path.replace("2026-11-18","2025-01-01"),headers=self._headers(actor)).json()
            self.assertEqual(other_date["attendance_records"],[])
        outside=self.client.get(path+"&team_only=true",headers=self._headers("DHR003"))
        self.assertEqual(outside.status_code,403)
