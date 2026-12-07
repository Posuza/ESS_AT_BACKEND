# backend/app/services/employees.py
from __future__ import annotations

from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.inspection import inspect as sa_inspect
from sqlalchemy.orm import Session

from app.core.constants import DBConstants
from app.core.error_messages import EMPLOYEE_NOT_FOUND_DETAIL
from app.models.departments import Department
from app.models.divisions import Divisions
from app.models.employees import Employees
from app.models.route import Route


# ฟิลด์ที่อนุญาตให้ส่งออกผ่าน GET /employees เท่านั้น
# ไม่ส่ง password ออกไปยัง Frontend
_EMPLOYEE_RESPONSE_FIELDS: tuple[str, ...] = (
    "employee_code",
    "role_id",
    "name_prefix_id",
    "first_name",
    "last_name",
    "profile_image_path",
    "profile_image_updated_at",
    "birth_date",
    "email",
    "phone_number",
    "address_id",
    "field_id",
    "department_id",
    "division_id",
    "position_id",
    "routes_id",
    "start_date",
    "leave_date",
    "is_active",
    "created_at",
    "updated_at",
    "created_by",
    "updated_by",
)


def employee_to_dict(employee: Employees) -> dict[str, Any]:
    """
    แปลง SQLAlchemy model เป็น dict
    ใช้กับ Compatibility service / Auth ภายในระบบ

    หมายเหตุ:
    - ฟังก์ชันนี้คงไว้เหมือนเดิม เพราะบางส่วนของระบบ Login
      อาจยังต้องใช้ข้อมูล model ทุกคอลัมน์
    """
    return {
        attr.key: getattr(employee, attr.key)
        for attr in sa_inspect(employee).mapper.column_attrs
    }


def employee_to_response_dict(
    employee: Employees,
    *,
    field_name: str | None = None,
    division_name: str | None = None,
    route_name: str | None = None,
) -> dict[str, Any]:
    """
    สร้างข้อมูลสำหรับ response_model=EmployeesResponse

    - จำกัดเฉพาะฟิลด์ที่ EmployeesResponse รองรับ
    - ไม่ส่ง password กลับไปที่ Frontend
    - เพิ่มชื่อ ภาค / เขต / เส้นทาง จาก JOIN
    """
    data = {
        field: getattr(employee, field, None)
        for field in _EMPLOYEE_RESPONSE_FIELDS
    }

    # ESS_PROFILE_EMPTY_AUDIT_FIX
    for key in ("created_by", "updated_by"):
        if isinstance(data.get(key), str) and not data[key].strip():
            data[key] = None

    data.update(
        {
            # ในระบบนี้ departments คือ ภาค
            "field_name": field_name.strip() if field_name else None,
            # divisions คือ เขต
            "division_name": division_name.strip() if division_name else None,
            # routes คือ เส้นทาง
            "route_name": route_name.strip() if route_name else None,
        }
    )

    return data


class EmployeesService:
    @staticmethod
    def _employee_with_patrol_area_stmt():
        """
        JOIN ข้อมูลชื่อ ภาค / เขต / เส้นทาง โดยใช้โครงสร้างจริงของระบบ

        employees.department_id -> departments.department_id -> ภาค
        employees.division_id   -> divisions.division_id     -> เขต
        employees.routes_id     -> routes.route_id           -> เส้นทาง

        ใช้ outerjoin เพื่อให้ข้อมูล employee ยังแสดงได้ แม้ข้อมูลอ้างอิง
        บางรายการเป็น NULL หรือไม่มีรายการในตารางปลายทาง
        """
        return (
            select(
                Employees,
                Department.department_name.label("field_name"),
                Divisions.division_name.label("division_name"),
                Route.route_name.label("route_name"),
            )
            .outerjoin(
                Department,
                Department.department_id == Employees.department_id,
            )
            .outerjoin(
                Divisions,
                Divisions.division_id == Employees.division_id,
            )
            .outerjoin(
                Route,
                Route.route_id == Employees.routes_id,
            )
        )

    @staticmethod
    def _row_to_response_dict(row: Any) -> dict[str, Any]:
        """
        แปลงผลลัพธ์จาก SELECT Employees + ข้อมูลภาค/เขต/เส้นทาง
        """
        row_mapping = row._mapping
        employee = row_mapping[Employees]

        return employee_to_response_dict(
            employee,
            field_name=row_mapping.get("field_name"),
            division_name=row_mapping.get("division_name"),
            route_name=row_mapping.get("route_name"),
        )

    # ============================================================
    # Methods เดิม: คง return type เป็น Employees เพื่อไม่กระทบ
    # AuditLog / Login / Service อื่นที่อาจเรียกใช้อยู่
    # ============================================================

    @staticmethod
    def get_employees(
        db: Session,
        skip: int = DBConstants.DEFAULT_PAGE_SKIP,
        limit: int = DBConstants.DEFAULT_PAGE_LIMIT,
    ) -> list[Employees]:
        stmt = (
            select(Employees)
            .where(Employees.is_active.is_(True))
            .order_by(Employees.employee_code.asc())
            .offset(skip)
            .limit(limit)
        )

        return list(db.scalars(stmt).all())

    @staticmethod
    def get_employee_by_code(
        db: Session,
        employee_code: str,
    ) -> Employees:
        stmt = (
            select(Employees)
            .where(
                Employees.employee_code == employee_code,
                Employees.is_active.is_(True),
            )
        )

        employee = db.scalar(stmt)

        if employee is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=EMPLOYEE_NOT_FOUND_DETAIL,
            )

        return employee

    # ============================================================
    # Methods ใหม่: ใช้เฉพาะ API /employees เพื่อส่งชื่อ
    # ภาค / เขต / เส้นทาง กลับไปให้ Frontend
    # ============================================================

    @staticmethod
    def get_employees_with_patrol_area(
        db: Session,
        skip: int = DBConstants.DEFAULT_PAGE_SKIP,
        limit: int = DBConstants.DEFAULT_PAGE_LIMIT,
    ) -> list[dict[str, Any]]:
        stmt = (
            EmployeesService._employee_with_patrol_area_stmt()
            .where(Employees.is_active.is_(True))
            .order_by(Employees.employee_code.asc())
            .offset(skip)
            .limit(limit)
        )

        rows = db.execute(stmt).all()

        return [
            EmployeesService._row_to_response_dict(row)
            for row in rows
        ]

    @staticmethod
    def get_employee_by_code_with_patrol_area(
        db: Session,
        employee_code: str,
    ) -> dict[str, Any]:
        stmt = (
            EmployeesService._employee_with_patrol_area_stmt()
            .where(
                Employees.employee_code == employee_code,
                Employees.is_active.is_(True),
            )
            .limit(1)
        )

        row = db.execute(stmt).first()

        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=EMPLOYEE_NOT_FOUND_DETAIL,
            )

        return EmployeesService._row_to_response_dict(row)

    @staticmethod
    def get_employee_by_code_or_none(
        db: Session,
        employee_code: str,
    ) -> Employees | None:
        """
        ใช้กับระบบ login/auth:
        - เจอ = คืน Employees
        - ไม่เจอ = คืน None
        - ไม่ throw error เพื่อให้ auth service สร้าง error message เอง
        """
        stmt = select(Employees).where(Employees.employee_code == employee_code)

        return db.scalar(stmt)

    @staticmethod
    def get_active_employee_by_code_or_none(
        db: Session,
        employee_code: str,
    ) -> Employees | None:
        stmt = (
            select(Employees)
            .where(
                Employees.employee_code == employee_code,
                Employees.is_active.is_(True),
            )
        )

        return db.scalar(stmt)

    @staticmethod
    def get_employee_display_name(employee: Employees) -> str:
        first_name = getattr(employee, "first_name", "") or ""
        last_name = getattr(employee, "last_name", "") or ""
        email = getattr(employee, "email", "") or ""
        employee_code = getattr(employee, "employee_code", "") or ""

        return f"{first_name} {last_name}".strip() or email or employee_code


class EmployeeService:
    """
    Compatibility class สำหรับโค้ด login ของทีม
    แต่ยังใช้ model/session ของโปรเจกต์เราเป็นหลัก

    หมายเหตุ:
    - ไม่เปิด create/update/delete employee ใน service นี้ก่อน
    - เพราะตาราง employees เป็นของระบบหลัก/ทีมอื่น
    - ถ้าต้องการเปิด register จริง ค่อยทำแยกและตรวจ field ให้ตรง DB ก่อน
    """

    def list_employees(
        self,
        db: Session,
        department_id: int | None = None,
        division_id: int | None = None,
        field_id: int | None = None,
        role_id: int | None = None,
        is_active: bool | None = None,
    ) -> list[dict[str, Any]]:
        stmt = select(Employees)

        if department_id is not None:
            stmt = stmt.where(Employees.department_id == department_id)

        if division_id is not None:
            stmt = stmt.where(Employees.division_id == division_id)

        if field_id is not None:
            stmt = stmt.where(Employees.field_id == field_id)

        if role_id is not None:
            stmt = stmt.where(Employees.role_id == role_id)

        if is_active is not None:
            stmt = stmt.where(Employees.is_active == is_active)

        stmt = stmt.order_by(Employees.employee_code.asc())

        employees = list(db.scalars(stmt).all())

        return [employee_to_dict(employee) for employee in employees]

    def get_employee(
        self,
        db: Session,
        employee_code: str,
        active_only: bool = False,
    ) -> dict[str, Any]:
        if active_only:
            employee = EmployeesService.get_active_employee_by_code_or_none(
                db,
                employee_code,
            )
        else:
            employee = EmployeesService.get_employee_by_code_or_none(
                db,
                employee_code,
            )

        if employee is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=EMPLOYEE_NOT_FOUND_DETAIL,
            )

        return employee_to_dict(employee)

    def get_employee_model(
        self,
        db: Session,
        employee_code: str,
        active_only: bool = False,
    ) -> Employees:
        if active_only:
            employee = EmployeesService.get_active_employee_by_code_or_none(
                db,
                employee_code,
            )
        else:
            employee = EmployeesService.get_employee_by_code_or_none(
                db,
                employee_code,
            )

        if employee is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=EMPLOYEE_NOT_FOUND_DETAIL,
            )

        return employee

    def create_employee(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="ระบบนี้ยังไม่เปิดให้สร้างพนักงานจาก Auth Service",
        )

    def update_employee(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="ระบบนี้ยังไม่เปิดให้อัปเดตพนักงานจาก Auth Service",
        )

    def delete_employee(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="ระบบนี้ยังไม่เปิดให้ลบพนักงานจาก Auth Service",
        )


# instance เผื่อไฟล์ทีม import ใช้งานแบบ object
employees_service = EmployeesService()
employee_service = EmployeeService()
