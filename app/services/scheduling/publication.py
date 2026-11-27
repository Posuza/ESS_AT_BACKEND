"""Publication preview and atomic publication. Caller owns the transaction."""
from collections import defaultdict
from sqlalchemy import text
from .roster_repository import require_sqlite, execute, get_roster, fail, one, rows
from .session_builder import make_sessions

def check_conflicts(db,p,records):
    existing=defaultdict(list)
    for row in rows(db,"""SELECT s.employee_code,s.work_date,s.planned_start_at,s.planned_end_at FROM at_schedule_session s
        JOIN at_schedule_member m ON s.employee_code=m.employee_code WHERE m.schedule_id=:id AND s.is_current=1
        AND s.work_date BETWEEN date(:start,'-1 day') AND date(:end,'+1 day')""",id=p["id"],start=p['start'],end=p['end']): existing[row['employee_code']].append(row)
    for r in records:
        conflict=any(x['work_date']==r['work_date'] or (x['planned_start_at'] and r['planned_start_at'] and x['planned_start_at']<r['planned_end_at'] and x['planned_end_at']>r['planned_start_at']) for x in existing[r['employee_code']])
        if conflict: fail(f'Published roster conflict for {r["employee_code"]} on {r["work_date"]}',409)

def publish(db,id,version,actor):
    require_sqlite(db)
    # SQLite serializes all writers; acquire the write lock before checking cross-roster conflicts.
    result=execute(db,"UPDATE at_schedule SET version=version+1 WHERE schedule_id=:id AND version=:v AND roster_managed=1 AND lifecycle_status='DRAFT'",id=id,v=version)
    p=get_roster(db,id)
    if result.rowcount!=1:
        if p['status']=='PUBLISHED' and p['version']==version+1 and not one(db,'SELECT 1 FROM at_schedule_session WHERE schedule_id=:id AND is_current=0 LIMIT 1',id=id):
            return {'id':id,'count':one(db,'SELECT count(*) AS n FROM at_schedule_session WHERE schedule_id=:id AND is_current=1',id=id)['n'],'status':'PUBLISHED','replayed':True}
        fail('Roster changed or already published',409)
    records=make_sessions(db,p,actor)
    check_conflicts(db,p,records)
    # Check all conflicts before insert, then bulk insert in bounded batches.
    sql=text('INSERT INTO at_schedule_session ('+','.join(records[0])+') VALUES ('+','.join(':'+k for k in records[0])+')') if records else None
    for n in range(0,len(records),1000): db.execute(sql,records[n:n+1000])
    execute(db,"UPDATE at_schedule_item SET lifecycle_status='PUBLISHED' WHERE schedule_id=:id AND is_current=1",id=id)
    execute(db,"UPDATE at_schedule SET lifecycle_status='PUBLISHED',updated_by=:actor,updated_at=CURRENT_TIMESTAMP WHERE schedule_id=:id",id=id,actor=actor)
    return {'id':id,'count':len(records),'status':'PUBLISHED'}


def preview(db,id,version,actor):
    require_sqlite(db)
    p=get_roster(db,id)
    if p['status']!='DRAFT' or p['version']!=version:
        fail('Roster changed or already published',409)
    records=make_sessions(db,p,actor)
    check_conflicts(db,p,records)
    counts={kind:sum(r['day_type']==kind for r in records) for kind in ('WORK','OFF','HOLIDAY')}
    return {'id':id,'version':version,'member_count':len(p['members']),'count':len(records),'counts':counts,'status':'READY','advisory':True}
