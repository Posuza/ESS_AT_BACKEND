"""Persistent weekly rules and bounded, append-only publication windows."""
import json
from datetime import date, timedelta
from collections import defaultdict
from .roster_repository import ITEM, execute, fail, get_roster, insert, now_day, one, require_sqlite, rows
from .roster_validation import date_range
from .session_builder import make_sessions
from .draft_overrides import apply_overrides
from .publication import check_conflicts
from .day_storage import store_day_items

OPEN_END='9999-12-31'

def configure(db,id,version,actor,weekly,members,overrides,end=None,ranges=None):
    require_sqlite(db)
    # Serialize configuration with publication before reading membership.
    lock=execute(db,'UPDATE at_schedule SET version=version WHERE schedule_code=:id AND version=:v AND roster_managed=1',id=id,v=version)
    if lock.rowcount!=1: fail('Roster changed',409)
    p=get_roster(db,id)
    if p['version']!=version or p['status']!='PUBLISHED': fail('Publish the initial roster before configuring rolling rules',409)
    if end is not None and end<p['start']: fail('Invalid group end')
    ranges=ranges or []
    def check_week(w):
        if set(w)!=set(map(str,range(1,8))): fail('Supply all seven weekdays')
        for slots in w.values():
            if not slots or len(slots)>12 or (len(slots)>1 and any(i['day_type']!='WORK' for i in slots)): fail('Invalid weekday slots')
    check_week(weekly)
    for n,r in enumerate(ranges):
        a,b=r['effective_from'],r['effective_to'] or OPEN_END
        if a<p['start'] or b<a or (end and b>end) or any(a<=(q['effective_to'] or OPEN_END) and b>=q['effective_from'] for q in ranges[:n]): fail('Invalid or overlapping shared rule periods')
        check_week(r['weekly'])
    # Existing member IDs are immutable once published; only append new periods.
    old=rows(db,'SELECT * FROM at_schedule_member WHERE schedule_code=:id',id=id)
    periods=[dict(employee_code=m['employee_code'],effective_from=m['effective_from'],effective_to=m['effective_to'] or OPEN_END) for m in members]
    by=defaultdict(list)
    col={'EMPLOYEE':'employee_code','FIELD':'field_id','DEPARTMENT':'department_id','DIVISION':'division_id'}[p['target_scope']]
    people={r['employee_code']:r for r in rows(db,f'SELECT employee_code,is_active,start_date,leave_date FROM employees WHERE {col}=:target',target=p['target_id'])}
    for m in periods:
        a,b=m['effective_from'],m['effective_to']; e=m['employee_code']
        person=people.get(e)
        if not person or not person['is_active']: fail('Employee outside active assignment scope')
        if person['start_date'] and a<str(person['start_date'])[:10]: fail('Membership precedes employment')
        if person['leave_date'] and b>str(person['leave_date'])[:10]: fail('Membership exceeds employment')
        date.fromisoformat(a);date.fromisoformat(b)
        if a<p['start'] or b<a or (end and b>end) or any(a<=x['effective_to'] and b>=x['effective_from'] for x in by[e]): fail('Invalid or overlapping membership')
        by[e].append(m)
    # Preserve membership identity and already-published dates; allow extensions or future closure.
    last=one(db,'SELECT MAX(work_date) d FROM at_schedule_day_item WHERE schedule_code=:id',id=id)['d']
    if not last: fail('Initial publication required',409)
    if end and end<last: fail('Group end precedes published dates',409)
    for m in old:
        match=next((x for x in periods if x['employee_code']==m['employee_code'] and x['effective_from']==m['effective_from']),None)
        if not match: fail('Retain existing membership start dates',409)
        if match['effective_to']!=m['effective_to']:
            if min(match['effective_to'],m['effective_to'])<last: fail('Cannot change membership inside published period',409)
            execute(db,'UPDATE at_schedule_member SET effective_to=:end WHERE schedule_member_code=:id',end=match['effective_to'],id=m['schedule_member_code'])
    for m in periods:
        if not any(x['employee_code']==m['employee_code'] and x['effective_from']==m['effective_from'] for x in old):
            if m['effective_from']<=last: fail('New membership must start after published dates',409)
            insert(db,'at_schedule_member',dict(m,schedule_code=id,assigned_by=actor))
    # The existing bounded draft remains valid; rolling configuration is independent.
    result=execute(db,'UPDATE at_schedule SET version=version+1,updated_by=:actor,updated_at=CURRENT_TIMESTAMP WHERE schedule_code=:id AND version=:v',id=id,v=version,actor=actor)
    if result.rowcount!=1: fail('Roster changed',409)
    execute(db,'''INSERT INTO at_schedule_rolling_rule(schedule_code,effective_to,weekly_json,overrides_json) VALUES(:id,:end,:weekly,:overrides)
      ON CONFLICT(schedule_code) DO UPDATE SET effective_to=excluded.effective_to,weekly_json=excluded.weekly_json,overrides_json=excluded.overrides_json''',id=id,end=end,weekly=json.dumps({'base':weekly,'ranges':ranges}),overrides=json.dumps(overrides))
    return configuration(db,id)

def configuration(db,id):
    p=get_roster(db,id); r=one(db,'SELECT * FROM at_schedule_rolling_rule WHERE schedule_code=:id',id=id)
    w=json.loads(r['weekly_json']) if r else {}
    return dict(id=id,version=p['version'],start=p['start'],end=r['effective_to'] if r else None,weekly=w.get('base',w) if r else None,ranges=w.get('ranges',[]),overrides=json.loads(r['overrides_json']) if r else [],members=p['members'],configured=bool(r))

def build(db,id,start,end,actor):
    conf=configuration(db,id); p=get_roster(db,id)
    if not conf['configured']: fail('Configure rolling rules first')
    dates=date_range(start,end)
    if not p['status']=='PUBLISHED': fail('Initial publication required',409)
    if start<=now_day() or start<p['start'] or (conf['end'] and end>conf['end']): fail('Window outside effective group period')
    if one(db,'SELECT 1 FROM at_schedule_day_item WHERE schedule_code=:id AND work_date BETWEEN :a AND :b LIMIT 1',id=id,a=start,b=end): fail('Window already contains published sessions',409)
    members=[dict(m,effective_from=max(start,m['effective_from']),effective_to=min(end,m['effective_to'])) for m in p['members'] if m['effective_from']<=end and m['effective_to']>=start]
    if not members: fail('No members in window')
    items=[]
    for d in dates:
        week=next((r['weekly'] for r in conf['ranges'] if r['effective_from']<=d<=(r['effective_to'] or OPEN_END)),conf['weekly'])
        for n,i in enumerate(week[str(date.fromisoformat(d).isoweekday())],1):
            items.append(dict({k:i.get(k) for k in ITEM},work_date=d,employee_code=None,shift_sequence=n))
    overrides=[]
    for o in conf['overrides']:
        a=max(start,o['effective_from']); b=min(end,o['effective_to'] or OPEN_END)
        if a<=b: overrides.append(dict(o,effective_from=a,effective_to=b))
    p=dict(p,start=start,end=end,members=members,items=items,overrides=overrides)
    p=apply_overrides(db,p)
    records=make_sessions(db,p,actor)
    check_conflicts(db,p,records)
    return p,records

def run(db,id,version,start,end,actor,publish=False):
    require_sqlite(db)
    if publish:
        result=execute(db,'UPDATE at_schedule SET version=version+1 WHERE schedule_code=:id AND version=:v',id=id,v=version)
        if result.rowcount!=1: fail('Roster changed',409)
    elif get_roster(db,id)['version']!=version: fail('Roster changed',409)
    p,records=build(db,id,start,end,actor)
    if publish:
        # Materialize daily source rows for existing session FK; range rules remain compact.
        seq=one(db,'SELECT COALESCE(MAX(sequence_no),0) n FROM at_schedule_item WHERE schedule_code=:id',id=id)['n']
        ids={}
        for i in p['items']:
            seq+=1
            key=(i['work_date'],i['employee_code'],i['shift_sequence'])
            execute(db,"UPDATE at_schedule_item SET is_current=0,lifecycle_status='RETIRED' WHERE schedule_code=:id AND specific_date=:d AND employee_code IS :e AND shift_sequence=:n AND is_current=1",id=id,d=key[0],e=key[1],n=key[2])
            ids[key]=insert(db,'at_schedule_item',dict(schedule_code=id,sequence_no=seq,match_type='DATE',specific_date=key[0],employee_code=key[1],shift_sequence=key[2],lifecycle_status='PUBLISHED',**{k:i[k] for k in ITEM}))
        for r in records:
            key=(r['work_date'],r['employee_code'],r['shift_sequence']);r['schedule_item_code']=ids.get(key) or ids[(key[0],None,key[2])]
        store_day_items(db, records, actor)
        execute(db,"UPDATE at_schedule SET lifecycle_status='PUBLISHED',period_end=MAX(period_end,:end),updated_by=:actor,updated_at=CURRENT_TIMESTAMP WHERE schedule_code=:id",id=id,actor=actor,end=end)
    return dict(id=id,version=version+int(publish),count=len(records),counts={k:sum(r['day_type']==k for r in records) for k in ('WORK','OFF','HOLIDAY')},status='PUBLISHED' if publish else 'READY')
