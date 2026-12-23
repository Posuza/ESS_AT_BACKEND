"""Capability reporting and organizational data selection."""
from sqlalchemy import and_, func, select
from app.models.positions import Position
from app.models.employees import Employees
from app.models.fields import Field
from app.models.departments import Department
from app.models.divisions import Divisions
from app.models.rbac import RbacCapabilityGroup, RbacPositionMapping

def position_scope(db, position_id):
    position = db.get(Position, position_id) if position_id else None
    if not position or not position.is_active:
        return None
    m, g = RbacPositionMapping, RbacCapabilityGroup
    groups = db.scalars(select(m.group_key).join(g, and_(
        g.consumer_key == m.consumer_key, g.group_key == m.group_key,
        g.semantic_version == m.semantic_version,
    )).where(m.consumer_key == "PRMS", m.position_id == position_id,
        m.semantic_version == 1, m.state == 1, m.ended_at.is_(None),
        m.effective_at <= func.current_timestamp()).limit(2)).all()
    if len(groups) != 1:
        return None
    key = groups[0].decode("utf-8") if isinstance(groups[0], bytes) else groups[0]
    return {"EXECUTIVE": "FIELD", "REGIONAL_DIRECTOR": "DEPARTMENT",
            "DISTRICT_MANAGER": "DIVISION"}.get(key)

def team_scope(db, actor):
    if not actor or not actor.is_active:
        return None
    kind = position_scope(db, actor.position_id)
    field = db.get(Field, actor.field_id) if actor.field_id else None
    if not kind or not field or not field.is_active:
        return None
    if kind in {"DEPARTMENT", "DIVISION"}:
        department = db.get(Department, actor.department_id) if actor.department_id else None
        if not department or not department.is_active or department.field_id != actor.field_id:
            return None
    if kind == "DIVISION":
        division = db.get(Divisions, actor.division_id) if actor.division_id else None
        if not division or not division.is_active or division.field_id != actor.field_id or division.department_id != actor.department_id:
            return None
    return kind

def team_employee_codes(db, actor):
    kind = team_scope(db, actor)
    if not kind:
        return []
    query = select(Employees.employee_code).where(Employees.is_active.is_(True), Employees.field_id == actor.field_id)
    if kind in {"DEPARTMENT", "DIVISION"}:
        query = query.where(Employees.department_id == actor.department_id)
    if kind == "DIVISION":
        query = query.where(Employees.division_id == actor.division_id)
    return list(db.scalars(query.order_by(Employees.employee_code)))

def hr_membership(db, actor):
    if not actor or not actor.is_active or actor.department_id != 12 or actor.division_id != 21:
        return False
    department, division = db.get(Department, 12), db.get(Divisions, 21)
    return bool(department and division and department.is_active and division.is_active
        and department.department_name.strip() == "ฝ่ายบริหารงานทั่วไป"
        and division.division_name.strip() == "ส่วนบริหารงานบุคคล"
        and division.department_id == department.department_id
        and actor.field_id == department.field_id == division.field_id)
