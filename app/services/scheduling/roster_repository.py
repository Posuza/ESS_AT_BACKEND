"""Roster persistence helpers (SQLite)."""
from datetime import datetime
from zoneinfo import ZoneInfo
from sqlalchemy import text
from fastapi import HTTPException

LOC=('checkin_location_type','checkin_location_id','checkout_location_type','checkout_location_id')
ITEM=('day_type','shift_id','work_mode','planned_start_time','planned_end_time','reason',*LOC)

def fail(message, code=400): raise HTTPException(code,message)


def now_day(): return datetime.now(ZoneInfo('Asia/Bangkok')).date().isoformat()


def rows(db,sql,**p): return [dict(r) for r in db.execute(text(sql),p).mappings()]


def one(db,sql,**p): return next(iter(rows(db,sql,**p)),None)


def execute(db,sql,**p): return db.execute(text(sql),p)


def insert(db,table,data):
    return db.execute(text(f"INSERT INTO {table} ({','.join(data)}) VALUES ({','.join(':'+k for k in data)})"),data).lastrowid


def require_sqlite(db):
    if db.get_bind().dialect.name!='sqlite': fail('Roster pilot currently requires SQLite',501)


def get_roster(db,id):
    s=one(db,'SELECT * FROM at_schedule WHERE schedule_id=:id AND roster_managed=1',id=id)
    if not s: fail('Roster not found',404)
    members=rows(db,'SELECT membership_id,employee_code,effective_from,effective_to FROM at_schedule_member WHERE schedule_id=:id ORDER BY employee_code,effective_from',id=id)
    items=rows(db,'SELECT schedule_item_id,specific_date AS work_date,employee_code,shift_sequence,'+','.join(ITEM)+' FROM at_schedule_item WHERE schedule_id=:id AND is_current=1 ORDER BY specific_date,employee_code,shift_sequence',id=id)
    return {'id':id,'code':s['schedule_code'],'name':s['schedule_name'],'start':s['period_start'],'end':s['period_end'],'target_scope':s['target_scope'],'target_id':s['target_id'],'version':s['version'],'status':s['lifecycle_status'],'source_design_id':s['source_design_id'],'source_design_version':s['source_design_version'],'members':members,'items':items,**{k:s[k] for k in LOC}}


