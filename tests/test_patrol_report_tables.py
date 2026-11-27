import sqlite3
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.schemas.route_site_location import RouteSiteLocationCreate
from app.services.checkpoint_assignment import CheckpointAssignmentService
from app.services.patrol_area import PatrolAreaService
from app.services.route_site_location import RouteSiteLocationService
from app.services.patrol_report_service import get_patrol_report_filter_options, get_patrol_report_rows


class TestPatrolReportTables(TestCase):
    def setUp(self):
        self.temporary_directory = TemporaryDirectory()
        database_path = Path(self.temporary_directory.name) / "patrol.db"
        source_path = Path(__file__).resolve().parents[2] / "database" / "guts_ess_dev.db"
        with sqlite3.connect(source_path) as source, sqlite3.connect(database_path) as target:
            source.backup(target)
        with sqlite3.connect(database_path) as database:
            database.execute("""
                INSERT INTO at_route_site_location (
                    route_site_location_id,routes_id,location_id,effective_from,created_by
                ) VALUES (990,90,901,'2026-10-01','ADM001')
            """)
            database.execute("""
                INSERT INTO at_schedule_item (
                    schedule_item_id,shift_id,route_site_location_id,plan_day,created_by
                ) VALUES (990,101,990,7,'ADM001')
            """)
            record_id = database.execute("""
                SELECT time_record_id FROM at_time_record
                WHERE employee_code='DUS001' AND work_date='2026-10-14'
            """).fetchone()[0]
            database.execute("""
                INSERT INTO at_assignment (
                    assignment_id,work_date,schedule_item_id,time_record_id,
                    assignment_status,started_at,completed_at,started_by,completed_by,created_by
                ) VALUES (990,'2026-10-14',990,?,'completed',
                          '2026-10-14 07:30:00','2026-10-14 16:20:00',
                          'DUS001','DUS001','ADM001')
            """, (record_id,))
            database.execute("""
                INSERT INTO at_assignment (
                    assignment_id,work_date,schedule_item_id,assignment_status,created_by
                ) VALUES (991,'2026-10-16',990,'pending','ADM001')
            """)
        self.engine = create_engine(f"sqlite:///{database_path}")

    def tearDown(self):
        self.engine.dispose()
        self.temporary_directory.cleanup()

    def test_one_route_can_cover_multiple_locations(self):
        with Session(self.engine) as database:
            RouteSiteLocationService.create_route_site_location(
                db=database,
                payload=RouteSiteLocationCreate(
                    routes_id=90,
                    location_id=902,
                    effective_from=date(2026, 10, 1),
                    created_by="ADM001",
                ),
            )
            mappings = RouteSiteLocationService.get_route_site_locations(
                db=database,
                routes_id=90,
                division_id=91,
            )
            self.assertEqual({mapping.location_id for mapping in mappings}, {901, 902})
            areas = PatrolAreaService.search_patrol_areas(
                db=database,
                contract_code="901",
            )
            self.assertEqual({area.division_id for area in areas}, {91})

    def test_route_without_division_cannot_receive_location(self):
        with Session(self.engine) as database:
            with self.assertRaises(HTTPException) as error:
                RouteSiteLocationService.create_route_site_location(
                    db=database,
                    payload=RouteSiteLocationCreate(
                        routes_id=1,
                        location_id=901,
                        effective_from=date(2026, 10, 1),
                        created_by="ADM001",
                    ),
                )
            self.assertEqual(error.exception.status_code, 400)

    def test_daily_assignments_derive_division_from_route(self):
        with Session(self.engine) as database:
            assignments = CheckpointAssignmentService.get_daily_checkpoint_assignments(
                db=database,
                work_date=date(2026, 10, 16),
                division_id=91,
                route_id=90,
            )
            self.assertEqual([assignment.assignment_id for assignment in assignments], [991])

    def test_planned_and_outside_plan_use_tables_without_views(self):
        with Session(self.engine) as database:
            options = get_patrol_report_filter_options(database)
            self.assertIn(901, {location.locationId for location in options.locations})
            planned = get_patrol_report_rows(
                database, plan_modes=["planned"],
                workday_start=date(2026, 10, 14), workday_end=date(2026, 10, 16),
                department_id=91, division_id=91,
            )
            self.assertEqual(len(planned), 2)
            self.assertEqual({row.status for row in planned}, {"completed", "pending"})
            self.assertEqual({row.contractCode for row in planned}, {"DEMO-HQ"})
            outside = get_patrol_report_rows(
                database, plan_modes=["outside_plan"],
                workday_start=date(2026, 10, 14), workday_end=date(2026, 10, 16),
                department_id=91, division_id=91,
            )
            self.assertEqual(len(outside), 1)
            self.assertEqual(outside[0].employeeCode, "DUS001")
