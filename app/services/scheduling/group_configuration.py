"""Transactional writes for group and immutable shift configuration."""
from datetime import datetime, time
from zoneinfo import ZoneInfo
from fastapi import HTTPException
from sqlalchemy import select, insert, update
from app.core.table_registry import get_table
from app.core.code_sequences import writer_lock

def now():
    return datetime.now(ZoneInfo("Asia/Bangkok")).replace(tzinfo=None)

def group_create(db, data, actor):
    writer_lock(db)
    t = get_table(db, "at_employee_group")
    name = data.employee_group_name.strip()
    if not name:
        raise HTTPException(422, "Group name is required")
    existing = db.execute(select(t.c.employee_group_code, t.c.employee_group_name)).all()
    if any(n.strip().casefold() == name.casefold() for _, n in existing):
        raise HTTPException(409, "Group name already exists")
    number = max((int(c[2:]) for c, _ in existing if c.startswith("WC") and c[2:].isascii() and c[2:].isdigit()), default=0) + 1
    code = f"WC{number}"
    values = dict(employee_group_code=code, employee_group_name=name, is_active=1,
                  created_by=actor, created_at=now())
    db.execute(insert(t).values(**values))
    db.commit()
    return values

def group_update(db, code, data, actor):
    writer_lock(db)
    t = get_table(db, "at_employee_group")
    a = get_table(db, "at_employee_group_assignment")
    existing = db.execute(select(t).where(t.c.employee_group_code == code)).mappings().first()
    if existing is None:
        raise HTTPException(404, "Employee group not found")
    name = data.employee_group_name.strip()
    if not name:
        raise HTTPException(422, "Group name is required")
    if any(n.strip().casefold() == name.casefold() for n in db.scalars(select(t.c.employee_group_name).where(t.c.employee_group_code != code))):
        raise HTTPException(409, "Group name already exists")
    if not data.is_active and db.execute(select(a.c.assignment_code).where(
        a.c.employee_group_code == code, a.c.is_active == 1
    ).limit(1)).first():
        raise HTTPException(409, "Group has active assignments")
    values = dict(employee_group_name=name, is_active=int(data.is_active),
                  updated_by=actor, updated_at=now())
    db.execute(update(t).where(t.c.employee_group_code == code).values(**values))
    db.commit()
    return {**dict(existing), **values}

def shift_create(db, data, actor):
    """Append one immutable version; never silently change published calendar rows."""
    writer_lock(db)
    t = get_table(db, "at_group_shift")
    calendar = get_table(db, "at_calendar_item")
    values = data.model_dump()
    code = values["group_shift_code"]
    effective = values["effective_at"]
    version = int(values["version"][1:])
    family = code.rsplit("-", 1)[0]
    values["shift_name"] = values["shift_name"].strip()
    if not values["shift_name"]:
        raise HTTPException(422, "Shift name is required")
    if effective.time() != time.min:
        raise HTTPException(422, "Shift version must take effect at Bangkok-local midnight")
    rows = db.execute(select(t)).mappings().all()
    family_rows = [r for r in rows if str(r["group_shift_code"]).rsplit("-",1)[0].casefold() == family.casefold()]
    if any(str(r["group_shift_code"]).casefold()==code.casefold() for r in rows):
        raise HTTPException(409, "Shift version already exists")
    if not family_rows:
        if version != 1:
            raise HTTPException(409, "New shift family must start with V1")
    else:
        previous = max(family_rows, key=lambda r:int(r["version"][1:]))
        if version != int(previous["version"][1:])+1:
            raise HTTPException(409, "Shift version must follow the latest version")
        if not previous["is_active"] or previous["terminated_at"] is not None:
            raise HTTPException(409, "Latest shift version is not open")
        if effective <= datetime.fromisoformat(str(previous["effective_at"])) or effective.date() < now().date():
            raise HTTPException(409, "New version requires a later non-retroactive effective date")
        if db.execute(select(calendar.c.calendar_item_code).where(
            calendar.c.group_shift_code == previous["group_shift_code"],
            calendar.c.work_date >= effective.date()).limit(1)).first():
            raise HTTPException(409, "Existing calendar dates reference the previous version; choose a later effective date")
        db.execute(update(t).where(t.c.group_shift_code==previous["group_shift_code"]).values(
            terminated_at=effective, updated_by=actor, updated_at=now()))
    values.update(is_used=0, is_active=1, created_by=actor, created_at=now())
    try:
        db.execute(insert(t).values(**values))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return values
