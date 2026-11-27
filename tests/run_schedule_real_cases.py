"""Run repeatable schedule API cases against a temporary copy of the SQLite DB.

Usage: cd backend && .venv/bin/python -m tests.run_schedule_real_cases
The original database is only read through SQLite's backup API.
"""
from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.security.security import create_access_token
from app.services.attendance_schedule import resolve_attendance_plan


SOURCE = Path(__file__).resolve().parents[2] / "database" / "guts_ess_dev.db"
WORK = date(2027, 3, 1)


def request(base: str, method: str, path: str, token: str, body: dict | None = None):
    payload = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        base + path, data=payload, method=method,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def expect(condition: bool, message: str):
    if not condition:
        raise AssertionError(message)
    print("PASS", message)


def main():
    with tempfile.TemporaryDirectory(prefix="guts-schedule-cases-") as directory:
        database_path = Path(directory) / "cases.db"
        with sqlite3.connect(SOURCE) as source, sqlite3.connect(database_path) as target:
            source.backup(target)
            original_records = source.execute("SELECT COUNT(*) FROM at_time_record").fetchone()[0]
            target.execute("UPDATE at_schedule_assignment SET is_active=0")
            target.commit()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        relative_database = os.path.relpath(database_path, Path.cwd())
        env = dict(os.environ, SQLITE_PATH=relative_database, SQLITE_DB_FILE=relative_database)
        server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
        )
        base = f"http://127.0.0.1:{port}"
        try:
            for _ in range(100):
                try:
                    urllib.request.urlopen(base + "/openapi.json", timeout=0.2).close()
                    break
                except (OSError, urllib.error.URLError):
                    if server.poll() is not None:
                        raise RuntimeError(server.stderr.read())
                    time.sleep(0.1)
            else:
                raise RuntimeError("API did not start")
            admin = create_access_token("ADM001")
            employee = create_access_token("DUS001")
            engine = create_engine(f"sqlite:///{database_path}")
            try:
                def plan(code: str, day: date):
                    with Session(engine) as session:
                        return resolve_attendance_plan(session, code, day)

                def make_schedule(code: str, items: list[dict], **extra):
                    status, result = request(base, "POST", "/api/attendance-schedules/", admin, {
                        "schedule_code": code, "schedule_name": code, "items": items, **extra,
                    })
                    expect(status == 201, f"create {code}: {status} {result}")
                    return result["schedule_id"]

                def assign(scope: str, target: str, schedule_id: int, start="2027-03-01", end="2027-03-07"):
                    status, result = request(base, "POST", "/api/attendance-schedules/assignments", admin, {
                        "target_scope": scope, "target_id": target, "schedule_id": schedule_id,
                        "effective_from": start, "effective_to": end,
                        "checkin_location_type": "REGISTERED", "checkin_location_id": 901,
                        "checkout_location_type": "REGISTERED", "checkout_location_id": 902,
                    })
                    expect(status == 201, f"assign {scope} {target}: {status} {result}")
                    return result["schedule_assign_id"]

                def week(shift=101):
                    return [{"weekday": day, "day_type": "WORK", "shift_id": shift, "work_mode": "ONSITE"}
                            for day in range(1, 8)]

                status, denied = request(base, "POST", "/api/attendance-schedules/", employee, {
                    "schedule_code": "DENIED", "schedule_name": "Denied", "items": week(),
                })
                expect(status == 403, f"ordinary employee cannot create a schedule: {status} {denied}")

                department = make_schedule("CASE-DEPT", week())
                assign("DEPARTMENT", "91", department)
                expect(plan("DUS001", WORK).schedule_id == department, "department plan reaches employee")
                expect(plan("DAD001", WORK) is None, "department plan excludes outsiders")

                division = make_schedule("CASE-DIV", week(102))
                assign("DIVISION", "91", division)
                expect(plan("DUS001", WORK).shift_id == 102, "division beats department for shared employee")

                personal = make_schedule("CASE-EMP", week(103))
                personal_assignment = assign("EMPLOYEE", "DUS001", personal)
                expect(plan("DUS001", WORK).shift_id == 103, "employee beats division")
                expect(plan("DWF001", WORK).shift_id == 102, "personal plan does not affect coworker")

                cycle_items = [
                    {"match_type": "CYCLE_DAY", "cycle_week": cycle, "weekday": day,
                     "day_type": "WORK" if day <= (5 if cycle == 1 else 6) else "OFF",
                     "shift_id": 101 if day <= (5 if cycle == 1 else 6) else None,
                     "work_mode": "ONSITE" if day <= (5 if cycle == 1 else 6) else None}
                    for cycle in (1, 2) for day in range(1, 8)
                ]
                cycle = make_schedule("CASE-CYCLE", cycle_items, period_type="WEEK", period_count=2,
                                      period_start="2027-03-01", repeat_enabled=True)
                assign("EMPLOYEE", "DNT001", cycle, "2027-03-01", "2027-04-04")
                expect(plan("DNT001", date(2027, 3, 6)).day_type == "OFF", "cycle week 1 Saturday off")
                expect(plan("DNT001", date(2027, 3, 13)).day_type == "WORK", "cycle week 2 Saturday working")
                expect(plan("DNT001", date(2027, 3, 20)).day_type == "OFF", "cycle repeats week 1")

                exact = make_schedule("CASE-DATE", [{"match_type": "DATE", "specific_date": "2027-03-01",
                    "day_type": "WORK", "shift_id": 101, "work_mode": "ONSITE"}], period_type="DAY",
                    period_start="2027-03-01", period_end="2027-03-01", repeat_enabled=False)
                status, _ = request(base, "POST", "/api/attendance-schedules/assignments", admin, {
                    "target_scope": "EMPLOYEE", "target_id": "DAD001", "schedule_id": exact,
                    "effective_from": "2027-03-01", "effective_to": "2027-03-02",
                })
                expect(status == 400, "exact date schedule rejects uncovered date")
                assign("EMPLOYEE", "DAD001", exact, "2027-03-01", "2027-03-01")
                expect(plan("DAD001", WORK).schedule_id == exact, "exact date plan resolves")

                status, item_result = request(base, "GET", "/api/hr/workspace", admin)
                exact_item = next(row for row in item_result["schedules"] if row["id"] == exact)["items"][0]
                status, result = request(base, "PATCH", f"/api/attendance-schedules/items/{exact_item['id']}", admin, {
                    "match_type": "DATE", "specific_date": "2027-03-01", "day_type": "OFF",
                })
                expect(status == 200, f"edit exact date item: {status} {result}")
                expect(plan("DAD001", WORK).day_type == "OFF", "edited item updates resolved plan")
                status, result = request(base, "DELETE", f"/api/attendance-schedules/items/{exact_item['id']}", admin)
                expect(status == 200, f"retire item: {status} {result}")
                expect(plan("DAD001", WORK) is None, "retired item no longer resolves")
                status, result = request(base, "POST", f"/api/attendance-schedules/{exact}/items", admin, {
                    "match_type": "DATE", "specific_date": "2027-03-01", "day_type": "WORK",
                    "shift_id": 101, "work_mode": "ONSITE",
                })
                expect(status == 201, f"add replacement item: {status} {result}")
                expect(plan("DAD001", WORK).day_type == "WORK", "replacement item restores the date")

                status, result = request(base, "POST", "/api/attendance-schedules/overrides", admin, {
                    "schedule_assign_id": personal_assignment, "work_date": "2027-03-01",
                    "day_type": "OFF", "reason": "Approved personal leave case",
                })
                expect(status == 201, f"request dated override: {status} {result}")
                override_id = result["override_id"]
                expect(plan("DUS001", WORK).day_type == "WORK", "pending override has no effect")
                status, result = request(base, "PATCH", f"/api/attendance-schedules/overrides/{override_id}/approval", admin,
                                         {"approval_status": "APPROVED"})
                expect(status == 200, f"approve override: {status} {result}")
                expect(plan("DUS001", WORK).day_type == "OFF", "approved override changes one date")
                expect(plan("DUS001", date(2027, 3, 2)).day_type == "WORK", "other dates retain template")

                status, workspace = request(base, "GET", "/api/hr/workspace", admin)
                expect(status == 200 and any(row["id"] == cycle for row in workspace["schedules"]),
                       "frontend workspace API returns new schedules")
                with sqlite3.connect(database_path) as db:
                    expect(db.execute("SELECT COUNT(*) FROM at_time_record").fetchone()[0] == original_records,
                           "test created no attendance records")
                with sqlite3.connect(SOURCE) as db:
                    expect(db.execute("SELECT COUNT(*) FROM at_time_record").fetchone()[0] == original_records,
                           "source attendance records unchanged")
            finally:
                engine.dispose()
        finally:
            server.terminate()
            try:
                server.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.communicate()


if __name__ == "__main__":
    main()
